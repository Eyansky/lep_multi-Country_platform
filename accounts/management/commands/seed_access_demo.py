import os
from secrets import token_urlsafe

from django.conf import settings
from django.contrib.auth.models import Group
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from accounts.access import is_operator
from accounts.models import CountryMembership, User
from accounts.services import set_membership
from countries.apps import HQ_GROUP
from countries.models import Country
from countries.policy import available_countries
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

        user, created = User.objects.get_or_create(
            username="demo_user", defaults={"is_staff": True}
        )
        if not user.is_active or not user.is_staff or is_operator(user):
            raise CommandError(
                "The username demo_user must belong to an ordinary active staff account."
            )

        generated = None
        if created:
            password = os.environ.get("DEMO_PASSWORD")
            if not password:
                password = generated = token_urlsafe(18)
            user.set_password(password)
            user.save(update_fields=("password",))

        user.groups.remove(Group.objects.get(name=HQ_GROUP))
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

        self.stdout.write("demo_user is a Westeros country officer.")
        if generated:
            self.stdout.write(f"Generated demo_user password: {generated}")
