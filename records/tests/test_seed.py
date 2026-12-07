from datetime import date, timedelta
from io import StringIO
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import transaction
from django.utils import timezone

from accounts.models import CountryMembership, MembershipChange, User
from countries.apps import HQ_GROUP
from countries.models import Country
from countries.policy import countries_with_roles, writable_countries
from records.models import AuditEvent, BeneficiaryRecord, District, Program
from records.services import register

pytestmark = pytest.mark.django_db
Role = CountryMembership.Role
Status = BeneficiaryRecord.Status


@pytest.fixture
def operator(settings):
    settings.DEBUG = True
    return User.objects.create_superuser("operator")


@pytest.fixture
def seed(operator, django_capture_on_commit_callbacks):
    def run(password="local-demo-test"):
        output = StringIO()
        with (
            patch.dict("os.environ", {"DEMO_PASSWORD": password}),
            django_capture_on_commit_callbacks(execute=True),
        ):
            call_command("seed_demo", operator=operator.username, stdout=output)
        return output.getvalue()

    return run


def test_seed_creates_the_operational_demo(seed):
    output = seed()
    assert "120 demo records (120 active, 0 pending, 0 rejected). Added 120." in output
    assert "85 demo records (75 active, 10 pending, 0 rejected). Added 85." in output
    assert "95 demo records (95 active, 0 pending, 0 rejected). Added 95." in output
    assert "Generated" not in output
    assert BeneficiaryRecord.objects.filter(is_imported=True).count() == 300
    assert BeneficiaryRecord.objects.filter(status=Status.ACTIVE).count() == 290
    assert BeneficiaryRecord.objects.filter(status=Status.PENDING).count() == 10
    assert (
        BeneficiaryRecord.objects.filter(
            country__code="ULT", verification_reference__isnull=False
        ).count()
        == 95
    )
    assert (
        BeneficiaryRecord.objects.filter(
            country__code__in=["WES", "ESS"], verification_reference__isnull=False
        ).count()
        == 0
    )
    assert not AuditEvent.objects.exists()
    assert MembershipChange.objects.count() == 12

    for country in Country.objects.all():
        assert District.objects.filter(country=country).count() == 3
        assert Program.objects.filter(country=country, is_active=True).count() == 3
        records = BeneficiaryRecord.objects.filter(country=country)
        today = timezone.localdate(timezone=ZoneInfo(country.timezone))
        assert records.earliest(
            "registration_date"
        ).registration_date >= today - timedelta(days=365)
        assert records.latest(
            "registration_date"
        ).registration_date == today - timedelta(days=1)
        assert (
            records.values("district_id", "program_id").distinct().order_by().count()
            == 9
        )

    people = User.objects.exclude(username="operator")
    assert people.count() == 10
    assert all(
        user.is_staff and user.check_password("local-demo-test") for user in people
    )
    mixed = people.get(username="mixed_role")
    assert dict(countries_with_roles(mixed).values_list("code", "viewer_role")) == {
        "WES": Role.OFFICER,
        "ESS": Role.ADMIN,
    }
    regional = people.get(username="regional_officer")
    assert dict(countries_with_roles(regional).values_list("code", "viewer_role")) == {
        "WES": Role.OFFICER,
        "ESS": Role.OFFICER,
    }
    hq = people.get(username="lep_admin")
    assert hq.memberships.get().role == Role.OFFICER
    assert set(countries_with_roles(hq).values_list("viewer_role", flat=True)) == {"hq"}
    assert countries_with_roles(hq).count() == 3
    assert not writable_countries(hq).exists()


def test_seed_repairs_missing_rows_without_rewriting_history(seed):
    seed()
    pending = BeneficiaryRecord.objects.filter(
        country__code="ESS", status=Status.PENDING
    )
    reviewed = pending.first()
    reviewed.status = Status.REJECTED
    reviewed.reviewed_by = User.objects.get(username="essos_admin")
    reviewed.reviewed_at = timezone.now()
    reviewed.save(update_fields=("status", "reviewed_by", "reviewed_at"))
    missing = pending.last()
    original_date = missing.registration_date
    reference = missing.beneficiary_reference
    country = missing.country
    district = missing.district
    program = missing.program
    missing.delete()

    live = register(
        actor=User.objects.get(username="essos_officer"),
        country_id=country.pk,
        district_id=district.pk,
        program_id=program.pk,
        beneficiary_reference="LOCAL-LIVE",
        registration_date=original_date,
    )
    demo = User.objects.get(username="demo_user")
    demo.groups.add(Group.objects.get(name=HQ_GROUP))
    CountryMembership.objects.create(user=demo, country=country, role=Role.ADMIN)
    demo.set_password("do-not-reset")
    demo.save(update_fields=("password",))
    regional = User.objects.get(username="regional_officer")
    regional.memberships.filter(country=country).update(is_active=False)

    future = timezone.now() + timedelta(days=28)
    with patch("django.utils.timezone.now", return_value=future):
        output = seed(password="different-password")
    assert "85 demo records (75 active, 9 pending, 1 rejected). Added 1." in output
    replacement = BeneficiaryRecord.objects.get(beneficiary_reference=reference)
    assert replacement.registration_date == original_date
    assert BeneficiaryRecord.objects.filter(
        pk=reviewed.pk,
        status=Status.REJECTED,
        reviewed_at=reviewed.reviewed_at,
        reviewed_by=reviewed.reviewed_by,
    ).exists()
    assert BeneficiaryRecord.objects.filter(pk=live.pk, is_imported=False).exists()
    assert AuditEvent.objects.get().object_id == live.pk
    assert User.objects.get(pk=demo.pk).check_password("do-not-reset")
    assert dict(
        countries_with_roles(User.objects.get(pk=demo.pk)).values_list(
            "code", "viewer_role"
        )
    ) == {"WES": Role.OFFICER}
    assert not regional.memberships.get(country=country).is_active
    audit_count = MembershipChange.objects.count()
    assert seed().count("Added 0.") == 3
    assert MembershipChange.objects.count() == audit_count
    assert BeneficiaryRecord.objects.count() == 301


def test_seed_generates_one_password_and_restores_missing_access_rows(seed):
    existing = User.objects.create_user(
        "essos_officer", is_staff=True, password="keep-me"
    )
    with patch(
        "accounts.management.demo.token_urlsafe", return_value="generated-test-value"
    ) as generate:
        output = seed(password="")
        assert output.count("generated-test-value") == 1
        assert generate.call_count == 1
        assert "Generated" not in seed(password="")
        assert generate.call_count == 1
    assert User.objects.get(username="demo_user").check_password("generated-test-value")
    existing.refresh_from_db()
    assert existing.check_password("keep-me")
    assert existing.memberships.get().country.code == "ESS"


def test_seed_does_not_announce_credentials_before_commit(
    operator, django_capture_on_commit_callbacks
):
    output = StringIO()
    with (
        patch.dict("os.environ", {"DEMO_PASSWORD": ""}),
        django_capture_on_commit_callbacks() as callbacks,
    ):
        with transaction.atomic():
            call_command("seed_demo", operator=operator.username, stdout=output)
            assert output.getvalue() == ""
    assert len(callbacks) == 1
    callbacks[0]()
    assert "Generated password for new demo users:" in output.getvalue()


def test_seed_aborts_after_an_existing_live_reference_conflict(
    seed, make_country, operator
):
    country = make_country("ULT", "Ulthos", requires_verification_reference=True)
    district = District.objects.create(country=country, name="Unrelated district")
    program = Program.objects.create(country=country, name="Unrelated program")
    record = BeneficiaryRecord.objects.create(
        country=country,
        district=district,
        program=program,
        created_by=operator,
        beneficiary_reference="DEMO-ULT-001",
        registration_date=date(2025, 4, 1),
        status=Status.ACTIVE,
    )
    with pytest.raises(CommandError, match="reserved demo reference"):
        seed()
    assert list(BeneficiaryRecord.objects.all()) == [record]
    assert list(Country.objects.all()) == [country]
    assert not User.objects.exclude(pk=operator.pk).exists()
    assert not MembershipChange.objects.exists()


def test_seed_preserves_existing_config_instead_of_overwriting_it(seed, make_country):
    country = make_country("ESS", "Essos")
    with pytest.raises(CommandError, match="Essos does not match"):
        seed()
    assert not country.config.requires_approval
    assert Country.objects.count() == 1
    assert not BeneficiaryRecord.objects.exists()


def test_seed_handles_conflicting_country_names(seed, make_country):
    country = make_country("EXT", "Westeros")
    with pytest.raises(CommandError, match="Could not provision Westeros"):
        seed()
    assert list(Country.objects.all()) == [country]
    assert not BeneficiaryRecord.objects.exists()


@pytest.mark.parametrize("conflict", ["privileged", "unexpected_hq", "territory"])
def test_seed_aborts_on_unsafe_user_access(seed, make_country, conflict):
    existing = User.objects.create_user(
        "essos_officer", is_staff=True, is_superuser=conflict == "privileged"
    )
    if conflict == "unexpected_hq":
        existing.groups.add(Group.objects.get(name=HQ_GROUP))
        match = "unexpected LEP Administrators grant"
    elif conflict == "territory":
        country = make_country("EXT", "Other country")
        CountryMembership.objects.create(
            user=existing, country=country, role=Role.ADMIN
        )
        match = "unexpected active country assignment"
    else:
        match = "Use an active staff essos_officer"
    with pytest.raises(CommandError, match=match):
        seed()
    assert list(User.objects.exclude(username="operator")) == [existing]
    assert not BeneficiaryRecord.objects.exists()
    assert not MembershipChange.objects.exists()


def test_seed_requires_debug_and_an_operator(settings, operator):
    client = User.objects.create_user("staff", is_staff=True)
    with pytest.raises(CommandError, match="Choose a platform operator"):
        call_command("seed_demo", operator=client.username)
    settings.DEBUG = False
    with pytest.raises(CommandError, match="DJANGO_DEBUG"):
        call_command("seed_demo", operator=operator.username)
    assert not Country.objects.exists()
