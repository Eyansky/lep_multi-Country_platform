from collections import Counter
from datetime import timedelta
from zoneinfo import ZoneInfo

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from accounts.management.demo import (
    DEMO_COUNTRIES,
    WALKTHROUGH_USER,
    DemoPassword,
    add_demo_arguments,
    lock_demo_hq_group,
    locked_demo_user,
    prepare_demo_countries,
    require_demo_operator,
    restore_walkthrough_user,
    validate_demo_adoptions,
)
from accounts.models import CountryMembership
from accounts.services import set_membership
from countries.workflows import DEFAULT_WORKFLOW
from records.models import BeneficiaryRecord, District, Program

Role = CountryMembership.Role
Status = BeneficiaryRecord.Status

ASSIGNMENTS = {
    "lep_admin": (("WES", Role.OFFICER),),
    "westeros_admin": (("WES", Role.ADMIN),),
    "westeros_officer": (("WES", Role.OFFICER),),
    "essos_admin": (("ESS", Role.ADMIN),),
    "essos_officer": (("ESS", Role.OFFICER),),
    "ulthos_admin": (("ULT", Role.ADMIN),),
    "ulthos_officer": (("ULT", Role.OFFICER),),
    "regional_officer": (("WES", Role.OFFICER), ("ESS", Role.OFFICER)),
    "mixed_role": (("ESS", Role.ADMIN), ("WES", Role.OFFICER)),
}
RECORD_FIXTURES = (
    ("WES", "westeros_officer", 120, 0),
    ("ESS", "essos_officer", 85, 10),
    ("ULT", "ulthos_officer", 95, 0),
)


def verify_demo_configs(countries):
    for code, name, approval, verification in DEMO_COUNTRIES:
        country = countries[code]
        config = country.config
        if (
            country.name,
            config.workflow,
            config.requires_approval,
            config.requires_verification_reference,
        ) != (name, DEFAULT_WORKFLOW, approval, verification):
            raise CommandError(f"{name} does not match the demo country configuration.")


def prepare_business_users(actor, users, countries, hq):
    for username, assignments in ASSIGNMENTS.items():
        user = users[username]
        if username != "lep_admin" and user.groups.filter(pk=hq.pk).exists():
            raise CommandError(
                f"{username} has an unexpected LEP Administrators grant."
            )
        expected = {countries[code].pk: role for code, role in assignments}
        current = {
            membership.country_id: membership for membership in user.memberships.all()
        }
        if any(
            membership.is_active and expected.get(country_id) != membership.role
            for country_id, membership in current.items()
        ):
            raise CommandError(
                f"{username} has an unexpected active country assignment."
            )
        for code, role in assignments:
            country = countries[code]
            if country.pk not in current:
                set_membership(actor=actor, user=user, country=country, role=role)


def registration_offset(number, total):
    return timedelta(days=1 + (number - 1) * 364 // total)


def seed_country_records(country, officer, total, pending):
    districts = [
        District.objects.get_or_create(country=country, name=name)[0]
        for name in ("Central", "North", "South")
    ]
    programs = [
        Program.objects.get_or_create(country=country, name=name)[0]
        for name in ("Food Assistance", "Livelihoods", "Education")
    ]
    indexes = {
        f"DEMO-{country.code}-{number:03d}": number for number in range(1, total + 1)
    }
    existing = {
        record.beneficiary_reference: record
        for record in BeneficiaryRecord.objects.filter(
            country=country, beneficiary_reference__in=indexes
        )
    }
    if any(not record.is_imported for record in existing.values()):
        raise CommandError(
            f"A live record in {country.name} uses a reserved demo reference."
        )

    if existing:
        first = next(iter(existing.values()))
        seed_date = first.registration_date + registration_offset(
            indexes[first.beneficiary_reference], total
        )
    else:
        seed_date = timezone.localdate(timezone=ZoneInfo(country.timezone))

    additions = []
    for reference, number in indexes.items():
        if reference in existing:
            continue
        additions.append(
            BeneficiaryRecord(
                country=country,
                district=districts[(number - 1) % len(districts)],
                program=programs[((number - 1) // len(districts)) % len(programs)],
                beneficiary_reference=reference,
                registration_date=seed_date - registration_offset(number, total),
                verification_reference=(
                    f"VERIFIED-{reference}"
                    if country.config.requires_verification_reference
                    else None
                ),
                status=Status.PENDING if number > total - pending else Status.ACTIVE,
                created_by=officer,
                is_imported=True,
            )
        )
    BeneficiaryRecord.objects.bulk_create(additions)
    counts = Counter(record.status for record in (*existing.values(), *additions))
    return (
        f"{country.name}: {total} demo records "
        f"({counts[Status.ACTIVE]} active, {counts[Status.PENDING]} pending, "
        f"{counts[Status.REJECTED]} rejected). Added {len(additions)}."
    )


class Command(BaseCommand):
    help = "Populate the local registration demo and restore missing fixtures."

    def add_arguments(self, parser):
        add_demo_arguments(parser)

    @transaction.atomic
    def handle(self, *args, **options):
        actor = require_demo_operator(options["operator"])
        password = DemoPassword()
        fixture_names = (*ASSIGNMENTS, WALKTHROUGH_USER)
        adoptions = validate_demo_adoptions(options["adopt_demo_user"], fixture_names)
        users = {}
        initialized = set()
        for username in sorted(fixture_names):
            user, initialize_access = locked_demo_user(
                username, password, adopt=username in adoptions
            )
            users[username] = user
            if initialize_access:
                initialized.add(username)
        hq = lock_demo_hq_group()
        countries = prepare_demo_countries(actor)
        verify_demo_configs(countries)
        prepare_business_users(actor, users, countries, hq)
        if "lep_admin" in initialized:
            users["lep_admin"].groups.add(hq)
        restore_walkthrough_user(
            actor=actor, user=users[WALKTHROUGH_USER], hq=hq, westeros=countries["WES"]
        )
        summary = [
            seed_country_records(countries[code], users[officer], total, pending)
            for code, officer, total, pending in RECORD_FIXTURES
        ]
        transaction.on_commit(lambda: self.report(summary, password))

    def report(self, summary, password):
        for line in summary:
            self.stdout.write(line)
        self.stdout.write("demo_user is a Westeros country officer.")
        if password.generated:
            self.stdout.write(
                f"Generated password for new demo users: {password.generated}"
            )
