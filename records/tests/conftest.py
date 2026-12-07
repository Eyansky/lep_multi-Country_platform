from datetime import date

import pytest

from accounts.models import User
from countries.models import Country, CountryConfig
from records.models import BeneficiaryRecord, District, Program


@pytest.fixture
def make_country():
    def create(code, name, **flags):
        country = Country.objects.create(code=code, name=name, is_active=True)
        CountryConfig.objects.create(country=country, **flags)
        return country

    return create


@pytest.fixture
def local_refs(make_country):
    country = make_country("WES", "Westeros")
    district = District.objects.create(country=country, name="North")
    program = Program.objects.create(country=country, name="Food Assistance")
    return country, district, program


@pytest.fixture
def record_fields(local_refs):
    country, district, program = local_refs
    return {
        "country": country,
        "district": district,
        "program": program,
        "beneficiary_reference": "LEP-001",
        "registration_date": date(2025, 4, 1),
        "status": BeneficiaryRecord.Status.ACTIVE,
        "created_by": User.objects.create_user("creator"),
    }
