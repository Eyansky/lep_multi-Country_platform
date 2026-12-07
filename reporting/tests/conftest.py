import pytest

from accounts.models import User
from records.models import BeneficiaryRecord, District, Program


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
