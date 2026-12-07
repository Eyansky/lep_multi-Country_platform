import pytest
from django.contrib.auth.models import Group

from accounts.models import CountryMembership, User
from countries.apps import HQ_GROUP
from countries.models import Country, CountryConfig
from records.models import BeneficiaryRecord, District, Program

PASSWORD = "example-password"


@pytest.fixture
def make_country():
    def create(code, name, *, configured=True, **fields):
        country = Country.objects.create(
            code=code, name=name, **{"is_active": True, **fields}
        )
        if configured:
            CountryConfig.objects.create(country=country)
        return country

    return create


@pytest.fixture
def make_user():
    """Create a user with (country, role) or (country, role, active) assignments."""

    def create(username, *assignments, hq=False, **fields):
        user = User.objects.create_user(username, password=PASSWORD, **fields)
        for country, role, *active in assignments:
            CountryMembership.objects.create(
                user=user, country=country, role=role, is_active=active != [False]
            )
        if hq:
            user.groups.add(Group.objects.get(name=HQ_GROUP))
        return user

    return create


@pytest.fixture
def add_records():
    """Create records in a country from (status, registration date) pairs."""
    creator = []

    def create(country, entries, *, district=None, program=None):
        if not creator:
            creator.append(User.objects.create_user("record-creator"))
        district = (
            district
            or District.objects.get_or_create(country=country, name="Central")[0]
        )
        program = (
            program
            or Program.objects.get_or_create(country=country, name="Food Assistance")[0]
        )
        start = BeneficiaryRecord.objects.filter(country=country).count()
        BeneficiaryRecord.objects.bulk_create(
            BeneficiaryRecord(
                country=country,
                district=district,
                program=program,
                beneficiary_reference=f"{country.code}-{start + number:03d}",
                status=status,
                registration_date=registered,
                created_by=creator[0],
            )
            for number, (status, registered) in enumerate(entries, start=1)
        )

    return create
