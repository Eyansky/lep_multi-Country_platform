from unittest.mock import patch

import pytest
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import ValidationError
from django.test import Client
from django.urls import reverse

from accounts.models import CountryMembership, User
from countries.apps import HQ_GROUP
from countries.models import Country
from records.models import AuditEvent, BeneficiaryRecord, District, Program

pytestmark = pytest.mark.django_db
Role = CountryMembership.Role
Status = BeneficiaryRecord.Status


@pytest.fixture
def admin_records(client, local_refs, make_country, record_fields):
    country, district, program = local_refs
    staff = User.objects.create_user("staff", is_staff=True)
    CountryMembership.objects.create(user=staff, country=country, role=Role.OFFICER)
    other = make_country("ESS", "Essos", requires_approval=True)
    other_district = District.objects.create(country=other, name="Essos district")
    other_program = Program.objects.create(country=other, name="Essos program")
    local = BeneficiaryRecord.objects.create(
        **record_fields, verification_reference="never-display-this-value"
    )
    foreign = BeneficiaryRecord.objects.create(
        **(
            record_fields
            | {
                "country": other,
                "district": other_district,
                "program": other_program,
                "beneficiary_reference": "ESS-EXISTING",
                "status": Status.PENDING,
            }
        )
    )
    client.force_login(staff)
    return staff, local, foreign


def record_url(page, record=None):
    args = [record.pk] if record is not None else []
    return reverse(f"admin:records_beneficiaryrecord_{page}", args=args)


def registration_payload(record, **overrides):
    return {
        "country": record.country_id,
        "district": record.district_id,
        "program": record.program_id,
        "registration_date": "2025-04-01",
        "beneficiary_reference": "NEW-001",
    } | overrides


def test_scoped_listing_search_filters_and_detail(client, admin_records):
    _, local, foreign = admin_records
    listing = client.get(record_url("changelist"))
    assert list(listing.context["cl"].result_list) == [local]
    for text in (
        foreign.beneficiary_reference,
        "Essos district",
        "Essos program",
        "Essos",
        "never-display-this-value",
    ):
        assert text not in listing.content.decode()
    for field, value in (
        ("country__id__exact", foreign.country_id),
        ("district__id__exact", foreign.district_id),
        ("program__id__exact", foreign.program_id),
        ("q", foreign.beneficiary_reference),
        ("q", "never-display-this-value"),
    ):
        response = client.get(record_url("changelist"), {field: value})
        assert response.context["cl"].result_count == 0
        assert record_url("change", foreign) not in response.content.decode()
    assert client.get(record_url("change", foreign)).status_code == 302
    detail = client.get(record_url("change", local)).content.decode()
    assert "Provided" in detail
    assert "never-display-this-value" not in detail
    assert 'name="_save"' not in detail
    assert (
        client.post(
            record_url("change", local), {"status": Status.REJECTED}
        ).status_code
        == 403
    )
    assert client.post(record_url("delete", local)).status_code == 403
    local.refresh_from_db()
    assert local.status == Status.ACTIVE
    assert not AuditEvent.objects.exists()


def test_register_via_admin_uses_config_and_ignores_attribution_fields(
    client, admin_records
):
    actor, _, essos = admin_records
    CountryMembership.objects.create(user=actor, country=essos.country, role=Role.ADMIN)
    selector = client.get(record_url("add"))
    assert "Continue to registration" in selector.content.decode()
    assert "Beneficiary reference" not in selector.content.decode()
    form = client.get(record_url("add"), {"country": essos.country_id}).content.decode()
    assert "Change country" in form
    assert "Essos district" in form
    assert "Food Assistance" not in form

    response = client.post(
        record_url("add"),
        registration_payload(
            essos,
            status=Status.REJECTED,
            created_by=essos.created_by_id,
            reviewed_at="2025-09-01",
        ),
        follow=True,
    )
    record = BeneficiaryRecord.objects.get(beneficiary_reference="NEW-001")
    assert response.status_code == 200
    assert response.redirect_chain[-1][0] == record_url("change", record)
    assert "Beneficiary record registered." in response.content.decode()
    assert "Not provided" in response.content.decode()
    assert record.status == Status.PENDING
    assert record.created_by == actor
    assert record.reviewed_at is None
    assert AuditEvent.objects.get().object_id == record.pk


def test_admin_denies_forged_countries_foreign_refs_and_revocation(
    client, admin_records
):
    actor, local, foreign = admin_records
    form = client.get(record_url("add")).content.decode()
    assert "Food Assistance" in form
    assert "Essos program" not in form
    assert "Change country" not in form
    assert "Verification reference (optional)" in form
    unauthorized_choice = client.get(record_url("add"), {"country": foreign.country_id})
    assert (
        "Choose a country where you can register beneficiaries."
        in unauthorized_choice.content.decode()
    )

    for value in (foreign.country_id, -1234, ""):
        response = client.post(
            record_url("add"), registration_payload(local, country=value)
        )
        assert response.status_code == 403
    response = client.post(
        record_url("add"),
        registration_payload(
            local, district=foreign.district_id, program=foreign.program_id
        ),
    )
    assert "Choose a district in this country." in response.content.decode()
    assert "Choose an active program in this country." in response.content.decode()

    actor.memberships.filter(country=local.country).update(is_active=False)
    listing = client.get(record_url("changelist"))
    assert listing.context["cl"].result_count == 0
    assert (
        "Beneficiary records" not in client.get(reverse("admin:index")).content.decode()
    )
    assert (
        client.post(record_url("add"), registration_payload(local)).status_code == 403
    )
    assert BeneficiaryRecord.objects.count() == 2
    assert not AuditEvent.objects.exists()


def test_hq_member_reads_all_scoped_records_and_cannot_register(client, admin_records):
    actor, local, foreign = admin_records
    actor.groups.add(Group.objects.get(name=HQ_GROUP))
    reply = client.get(record_url("changelist"))
    assert set(reply.context["cl"].result_list) == {local, foreign}
    assert "Add beneficiary record" not in reply.content.decode()
    assert client.get(record_url("change", foreign)).status_code == 200
    assert client.get(record_url("add")).status_code == 403
    assert (
        client.post(record_url("add"), registration_payload(local)).status_code == 403
    )
    assert not AuditEvent.objects.exists()


def test_validation_errors_are_inline_and_verification_input_is_not_echoed(
    client, admin_records
):
    _, local, _ = admin_records
    local.country.config.requires_verification_reference = True
    local.country.config.save()
    missing = client.post(record_url("add"), registration_payload(local))
    assert "This field is required." in missing.content.decode()
    response = client.post(
        record_url("add"),
        registration_payload(
            local,
            beneficiary_reference=local.beneficiary_reference,
            verification_reference="never-echo-this-input",
        ),
    )
    content = response.content.decode()
    assert (
        "This beneficiary reference is already registered in this country." in content
    )
    assert "never-echo-this-input" not in content
    assert 'aria-invalid="true"' in content
    assert not AuditEvent.objects.exists()


def test_admin_displays_domain_validation_from_a_changed_program(client, admin_records):
    _, local, _ = admin_records
    with patch(
        "records.admin.register",
        side_effect=ValidationError(
            {"program": "Choose an active program in this country."}
        ),
    ):
        response = client.post(record_url("add"), registration_payload(local))
    assert response.context["form"].errors["program"] == [
        "Choose an active program in this country."
    ]
    assert BeneficiaryRecord.objects.count() == 2


def test_admin_registration_requires_csrf(admin_records):
    actor, local, _ = admin_records
    client = Client(enforce_csrf_checks=True)
    client.force_login(actor)
    assert (
        client.post(record_url("add"), registration_payload(local)).status_code == 403
    )
    client.get(record_url("add"))
    token = client.cookies["csrftoken"].value
    assert (
        client.post(
            record_url("add"), registration_payload(local, csrfmiddlewaretoken=token)
        ).status_code
        == 302
    )
    assert AuditEvent.objects.count() == 1


def test_operator_provisions_fourth_country_reference_data_and_officer_registers(
    client, make_country
):
    operator = User.objects.create_user("operator", is_staff=True)
    operator.user_permissions.add(Permission.objects.get(codename="provision_platform"))
    other = make_country("WES", "Westeros")
    client.force_login(operator)
    response = client.post(
        reverse("admin:countries_country_add"),
        {
            "code": "SUM",
            "name": "Summer Isles",
            "timezone": "UTC",
            "currency": "USD",
            "is_active": "on",
            "workflow": "standard",
            "requires_approval": "on",
        },
    )
    assert response.status_code == 302
    country = Country.objects.get(code="SUM")
    for model_name, payload in (
        ("district", {"name": "Eastern district"}),
        ("program", {"name": "Education", "is_active": "on"}),
    ):
        assert (
            client.post(
                reverse(f"admin:records_{model_name}_add"),
                payload | {"country": country.pk},
            ).status_code
            == 302
        )
    district = District.objects.get(country=country)
    program = Program.objects.get(country=country)
    change = reverse("admin:records_program_change", args=[program.pk])
    assert (
        client.post(change, {"name": "Learning", "country": other.pk}).status_code
        == 302
    )
    program.refresh_from_db()
    assert program.name == "Learning"
    assert not program.is_active
    assert program.country == country
    assert (
        client.get(
            reverse("admin:records_program_delete", args=[program.pk])
        ).status_code
        == 403
    )
    assert (
        client.post(change, {"name": program.name, "is_active": "on"}).status_code
        == 302
    )
    assert client.get(record_url("add")).status_code == 403

    officer = User.objects.create_user("summer-officer", is_staff=True)
    CountryMembership.objects.create(user=officer, country=country, role=Role.OFFICER)
    client.force_login(officer)
    assert client.get(reverse("admin:records_program_changelist")).status_code == 403
    assert (
        client.post(
            reverse("admin:records_district_add"),
            {"country": country.pk, "name": "Denied"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            record_url("add"),
            {
                "country": country.pk,
                "district": district.pk,
                "program": program.pk,
                "beneficiary_reference": "SUM-01",
                "registration_date": "2025-06-01",
            },
        ).status_code
        == 302
    )
    assert BeneficiaryRecord.objects.get().status == Status.PENDING
    assert AuditEvent.objects.count() == 1
