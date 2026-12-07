import os
from secrets import token_urlsafe

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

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


class Command(BaseCommand):
    help = "Prepare the local country-assignment walkthrough."

    def add_arguments(self, parser):
        parser.add_argument(
            "--operator", required=True, help="Username of a platform operator"
        )

    @transaction.atomic
    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError(
                "This walkthrough is available only with DJANGO_DEBUG enabled."
            )

        actor = User.objects.filter(username=options["operator"]).first()
        if actor is None or not is_operator(actor):
            raise CommandError("Choose a platform operator.")

        hq = read_only_hq_groups().first()
        if hq is None:
            raise CommandError(
                "Set up LEP Administrators with only the View all active countries permission."
            )

        user, created = User.objects.select_for_update().get_or_create(
            username="demo_user", defaults={"is_staff": True}
        )
        ordinary_demo = ordinary_accounts(
            User.objects.filter(pk=user.pk, is_active=True, is_staff=True)
        )
        if not ordinary_demo.exists():
            raise CommandError(
                "Use an active staff demo_user with no direct permissions or groups "
                "other than the read-only LEP Administrators group."
            )

        countries = {}
        for code, name, approval, verification in DEMO_COUNTRIES:
            country = Country.objects.filter(code=code).first()
            if country is None:
                country = save_country(
                    actor=actor,
                    country=Country(code=code, name=name, is_active=True),
                    workflow=DEFAULT_WORKFLOW,
                    requires_approval=approval,
                    requires_verification_reference=verification,
                )
            if not available_countries().filter(pk=country.pk).exists():
                raise CommandError(
                    f"{country.name} must have an active, valid configuration."
                )
            countries[code] = country

        generated = None
        if created:
            password = os.environ.get("DEMO_PASSWORD")
            if not password:
                password = generated = token_urlsafe(18)
            user.set_password(password)
            user.save(update_fields=("password",))

        user.groups.remove(hq)
        westeros = countries["WES"]
        for membership in user.memberships.filter(is_active=True).exclude(
            country=westeros
        ):
            set_membership(
                actor=actor,
                user=user,
                country=membership.country,
                role=membership.role,
                is_active=False,
            )
        set_membership(
            actor=actor,
            user=user,
            country=westeros,
            role=CountryMembership.Role.OFFICER,
        )

        fresh_user = User.objects.get(pk=user.pk)
        effective_roles = list(
            countries_with_roles(fresh_user).values_list("pk", "viewer_role")
        )
        if effective_roles != [(westeros.pk, CountryMembership.Role.OFFICER)]:
            raise CommandError(
                "Could not restore Westeros-only officer access for demo_user."
            )

        self.stdout.write("demo_user is a Westeros country officer.")
        if generated:
            self.stdout.write(f"Generated demo_user password: {generated}")
