import os
from secrets import token_urlsafe

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.management.base import CommandError

from accounts.access import is_operator, ordinary_accounts, read_only_hq_groups
from accounts.models import CountryMembership, User
from accounts.services import set_membership
from countries.models import Country
from countries.policy import available_countries, countries_with_roles
from countries.services import save_country
from countries.workflows import DEFAULT_WORKFLOW

DEMO_COUNTRIES = (
    ("WES", "Westeros", False, False),
    ("ESS", "Essos", True, False),
    ("ULT", "Ulthos", False, True),
)
WALKTHROUGH_USER = "demo_user"


class DemoPassword:
    def __init__(self):
        self.configured = os.environ.get("DEMO_PASSWORD")
        self.generated = None

    def for_new_user(self):
        if self.configured:
            return self.configured
        if self.generated is None:
            self.generated = token_urlsafe(18)
        return self.generated


def require_demo_operator(username):
    if not settings.DEBUG:
        raise CommandError(
            "This walkthrough is available only with DJANGO_DEBUG enabled."
        )
    operator = User.objects.filter(username=username).first()
    if operator is None or not is_operator(operator):
        raise CommandError("Choose a platform operator.")
    return operator


def add_demo_arguments(parser):
    parser.add_argument(
        "--operator", required=True, help="Username of a platform operator"
    )
    parser.add_argument(
        "--adopt-demo-user",
        action="append",
        default=[],
        metavar="USERNAME",
        help="Explicitly adopt an existing fixture account. Repeat for each account.",
    )


def validate_demo_adoptions(usernames, fixture_names):
    adoptions = set(usernames)
    invalid = adoptions.difference(fixture_names)
    if invalid:
        raise CommandError(f"Unknown demo fixture: {', '.join(sorted(invalid))}.")
    return adoptions


def locked_demo_user(username, password, *, adopt):
    accounts = User.objects.select_for_update()
    if adopt:
        user = accounts.filter(username=username).first()
        if user is None:
            raise CommandError(f"Cannot adopt {username}. The account does not exist.")
        created = False
    else:
        user, created = accounts.get_or_create(
            username=username, defaults={"is_staff": True, "is_demo_account": True}
        )
    ordinary_demo = ordinary_accounts(
        User.objects.filter(pk=user.pk, is_active=True, is_staff=True)
    )
    if not ordinary_demo.exists():
        raise CommandError(
            f"Use an active staff {username} with no direct permissions or groups "
            "other than the read-only LEP Administrators group."
        )
    newly_adopted = not user.is_demo_account
    if newly_adopted:
        if not adopt:
            raise CommandError(
                f"{username} already exists outside the demo. To reuse it, "
                f"verify the account and pass --adopt-demo-user {username}."
            )
        user.is_demo_account = True
        user.save(update_fields=("is_demo_account",))
    if created:
        user.set_password(password.for_new_user())
        user.save(update_fields=("password",))
    return user, created or newly_adopted


def lock_demo_hq_group():
    # Follow UserAdmin's lock order: take the user rows before locking the group.
    hq = read_only_hq_groups(lock=True).first()
    if hq is None:
        raise CommandError(
            "Set up LEP Administrators with only the View all active countries permission."
        )
    return hq


def prepare_demo_countries(actor):
    countries = {}
    for code, name, approval, verification in DEMO_COUNTRIES:
        country = Country.objects.select_for_update().filter(code=code).first()
        if country is None:
            try:
                country = save_country(
                    actor=actor,
                    country=Country(code=code, name=name, is_active=True),
                    workflow=DEFAULT_WORKFLOW,
                    requires_approval=approval,
                    requires_verification_reference=verification,
                )
            except ValidationError as error:
                raise CommandError(
                    f"Could not provision {name}. Check the country name and code."
                ) from error
        if not available_countries().filter(pk=country.pk).exists():
            raise CommandError(
                f"{country.name} must have an active, valid configuration."
            )
        countries[code] = country
    return countries


def restore_walkthrough_user(*, actor, user, hq, westeros):
    user.groups.remove(hq)
    for membership in user.memberships.filter(is_active=True).exclude(country=westeros):
        set_membership(
            actor=actor,
            user=user,
            country=membership.country,
            role=membership.role,
            is_active=False,
        )
    set_membership(
        actor=actor, user=user, country=westeros, role=CountryMembership.Role.OFFICER
    )
    fresh_user = User.objects.get(pk=user.pk)
    effective_roles = list(
        countries_with_roles(fresh_user).values_list("pk", "viewer_role")
    )
    if effective_roles != [(westeros.pk, CountryMembership.Role.OFFICER)]:
        raise CommandError(
            "Could not restore Westeros-only officer access for demo_user."
        )
