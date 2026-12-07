import pytest
from django.contrib.admin.models import LogEntry
from django.contrib.auth.models import Group
from django.contrib.messages import get_messages
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from pytest_django.asserts import assertContains, assertNotContains

from accounts.models import CountryMembership, User
from countries.apps import HQ_GROUP
from records.models import AuditEvent, BeneficiaryRecord, District, Program

pytestmark = pytest.mark.django_db
Role = CountryMembership.Role
Status = BeneficiaryRecord.Status


@pytest.fixture
def setup(record_fields, make_country):
    westeros = record_fields["country"]
    essos = make_country("ESS", "Essos", requires_approval=True)

    def record(reference, status=Status.PENDING, country=westeros):
        fields = record_fields | {"beneficiary_reference": reference, "status": status}
        if country != westeros:
            fields |= {
                "country": country,
                "district": District.objects.create(country=country, name=reference),
                "program": Program.objects.create(country=country, name=reference),
            }
        return BeneficiaryRecord.objects.create(**fields)

    def staff(username, *assignments, hq=False):
        user = User.objects.create_user(username, is_staff=True)
        for country, role in assignments:
            CountryMembership.objects.create(user=user, country=country, role=role)
        if hq:
            user.groups.add(Group.objects.get(name=HQ_GROUP))
        return user

    return {
        "first": record("WES-PENDING-1"),
        "second": record("WES-PENDING-2"),
        "active": record("WES-ACTIVE", Status.ACTIVE),
        "essos": record("ESS-PENDING", country=essos),
        "admin": staff("wes-admin", (westeros, Role.ADMIN)),
        "officer": staff("wes-officer", (westeros, Role.OFFICER)),
        # HQ stays read-only even with a local administrator assignment.
        "hq": staff("hq-reader", (westeros, Role.ADMIN), hq=True),
        "mixed": staff("mixed", (essos, Role.ADMIN), (westeros, Role.OFFICER)),
    }


def url(page, record=None):
    args = [record.pk] if record is not None else []
    return reverse(f"admin:records_beneficiaryrecord_{page}", args=args)


def run_action(client, action, records, **extra):
    return client.post(
        url("changelist"),
        {
            "action": action,
            "_selected_action": [record.pk for record in records],
            **extra,
        },
    )


def messages_of(response):
    return [str(message) for message in get_messages(response.wsgi_request)]


def statuses(*records):
    return [BeneficiaryRecord.objects.get(pk=record.pk).status for record in records]


@pytest.mark.parametrize(
    "action, extra, status, verb",
    [
        ("approve_selected", {}, Status.ACTIVE, "Approved"),
        # Rejection runs once its confirmation page is submitted.
        ("reject_selected", {"post": "yes"}, Status.REJECTED, "Rejected"),
    ],
)
def test_changelist_action_reviews_pending_records_and_skips_the_rest(
    client, setup, action, extra, status, verb
):
    client.force_login(setup["admin"])
    selected = [setup["first"], setup["second"], setup["active"]]

    response = run_action(client, action, selected, **extra)

    assert response.status_code == 302
    assert messages_of(response) == [
        f"{verb} 2 records.",
        "Skipped 1 record that is not pending or not in a country you administer.",
    ]
    assert statuses(*selected) == [status, status, Status.ACTIVE]
    assert sorted(
        AuditEvent.objects.values_list("object_id", "actor__username")
    ) == sorted((record.pk, "wes-admin") for record in selected[:2])
    assert sorted(
        LogEntry.objects.values_list("object_id", "change_message")
    ) == sorted((str(record.pk), verb) for record in selected[:2])


def test_action_messages_report_only_what_happened(client, setup):
    client.force_login(setup["admin"])

    skipped = run_action(client, "approve_selected", [setup["active"]])
    assert messages_of(skipped) == [
        "Skipped 1 record that is not pending or not in a country you administer."
    ]
    client.get(url("changelist"))

    approved = run_action(client, "approve_selected", [setup["first"]])
    assert messages_of(approved) == ["Approved 1 record."]


def test_mixed_role_reviews_only_where_it_administers(client, setup):
    client.force_login(setup["mixed"])

    response = run_action(client, "approve_selected", [setup["essos"], setup["first"]])

    assert messages_of(response) == [
        "Approved 1 record.",
        "Skipped 1 record that is not pending or not in a country you administer.",
    ]
    assert statuses(setup["essos"], setup["first"]) == [Status.ACTIVE, Status.PENDING]


@pytest.mark.parametrize("user", ["officer", "hq"])
def test_review_actions_are_unavailable_without_local_administration(
    client, setup, user
):
    client.force_login(setup[user])
    changelist = client.get(url("changelist"))
    assert changelist.status_code == 200
    assertNotContains(changelist, "approve_selected")
    assertNotContains(changelist, "reject_selected")

    run_action(client, "approve_selected", [setup["first"]])
    assert statuses(setup["first"]) == [Status.PENDING]
    assert not AuditEvent.objects.exists()


def test_change_page_offers_review_only_for_reviewable_records(client, setup):
    client.force_login(setup["admin"])
    page = client.get(url("change", setup["first"]))
    assertContains(page, "<h2>Review this registration</h2>", html=True)
    assertContains(
        page,
        '<input type="submit" class="default" value="Approve" '
        f'formaction="{url("approve", setup["first"])}">',
        html=True,
    )
    assertContains(
        page,
        f'<input type="submit" value="Reject" formaction="{url("reject", setup["first"])}">',
        html=True,
    )
    assertContains(page, 'maxlength="500"')
    assertContains(
        page, '<label for="id_review_note">Note (optional):</label>', html=True
    )

    assertNotContains(client.get(url("change", setup["active"])), "review-form")
    for user in ("officer", "hq"):
        client.force_login(setup[user])
        assertNotContains(client.get(url("change", setup["first"])), "review-form")


def test_change_page_approves_with_a_note_and_refuses_a_second_review(client, setup):
    client.force_login(setup["admin"])
    record = setup["first"]

    approved = client.post(url("approve", record), {"note": " Visit confirmed. "})
    assert approved.status_code == 302
    assert approved["Location"] == url("change", record)
    assert messages_of(approved) == ["Approved WES-PENDING-1."]
    event = AuditEvent.objects.get()
    assert (event.action, event.metadata["note"]) == (
        "record.approved",
        "Visit confirmed.",
    )
    # The change page now shows the note and no longer offers review.
    page = client.get(approved["Location"])
    assertNotContains(page, "review-form")
    assertContains(page, '<div class="readonly">Visit confirmed.</div>', html=True)
    history = client.get(url("history", record))
    assertContains(history, "Approved")
    assertContains(history, "wes-admin")

    again = client.post(url("reject", record), {"note": ""})
    assert again.status_code == 302
    assert messages_of(again) == ["This record has already been reviewed."]
    assert statuses(record) == [Status.ACTIVE]
    assert AuditEvent.objects.count() == 1


def test_change_page_reports_an_invalid_note_without_changes(client, setup):
    client.force_login(setup["admin"])

    response = client.post(url("reject", setup["first"]), {"note": "x" * 501})

    assert response.status_code == 302
    assert messages_of(response) == ["Enter at most 500 characters."]
    assert statuses(setup["first"]) == [Status.PENDING]
    assert not AuditEvent.objects.exists()


def test_forged_review_posts_are_refused(client, setup):
    record = setup["first"]
    for user in ("officer", "hq"):
        client.force_login(setup[user])
        assert client.post(url("approve", record)).status_code == 403

    # Out-of-scope and unknown IDs get the standard "doesn't exist" redirect.
    client.force_login(setup["admin"])
    for target in (setup["essos"].pk, 10_000):
        response = client.post(
            reverse("admin:records_beneficiaryrecord_approve", args=[target])
        )
        assert response.status_code == 302
        assert response["Location"] == reverse("admin:index")
    assert client.get(url("approve", record)).status_code == 405

    assert statuses(record, setup["essos"]) == [Status.PENDING, Status.PENDING]
    assert not AuditEvent.objects.exists()


def test_review_posts_require_csrf(setup):
    client = Client(enforce_csrf_checks=True)
    client.force_login(setup["admin"])

    assert client.post(url("approve", setup["first"])).status_code == 403
    assert statuses(setup["first"]) == [Status.PENDING]


def test_review_note_row_is_empty_until_a_note_is_given(client, setup):
    client.force_login(setup["admin"])
    record = setup["first"]
    assertContains(
        client.get(url("change", record)),
        '<div class="readonly">Not reviewed yet</div>',
        html=True,
    )

    client.post(url("reject", record), {"note": ""})

    page = client.get(url("change", record))
    assertContains(page, "<label>Review note:</label>", html=True)
    assertContains(page, '<div class="readonly">No note</div>', html=True)


def test_bulk_rejection_asks_for_confirmation_first(client, setup):
    client.force_login(setup["admin"])
    selected = [setup["first"], setup["second"], setup["active"], setup["essos"]]

    page = run_action(client, "reject_selected", selected)

    assert page.status_code == 200
    assertContains(page, "Reject 2 pending records?")
    # The Essos record is outside the admin's scope and never reaches the action.
    assertContains(page, "1 other selected record is not pending")
    assertContains(page, "<li>WES-PENDING-1 (Westeros)</li>", html=True)
    assertContains(page, "<li>WES-PENDING-2 (Westeros)</li>", html=True)
    assertNotContains(page, "WES-ACTIVE")
    # Only the reviewable records are carried to the confirmation.
    for record, carried in ((setup["first"], True), (setup["active"], False)):
        hidden = f'<input type="hidden" name="_selected_action" value="{record.pk}">'
        (assertContains if carried else assertNotContains)(page, hidden, html=True)
    assertContains(page, 'maxlength="500"')
    assertContains(page, "No, take me back")
    assert statuses(setup["first"], setup["second"]) == [Status.PENDING] * 2
    assert not AuditEvent.objects.exists()


def test_confirmed_bulk_rejection_saves_the_note(client, setup):
    client.force_login(setup["admin"])
    selected = [setup["first"], setup["second"]]

    response = run_action(
        client, "reject_selected", selected, post="yes", note=" Duplicate batch. "
    )

    assert response.status_code == 302
    assert messages_of(response) == ["Rejected 2 records."]
    assert statuses(*selected) == [Status.REJECTED] * 2
    assert set(AuditEvent.objects.values_list("metadata__note", flat=True)) == {
        "Duplicate batch."
    }


def test_bulk_rejection_with_an_invalid_note_shows_the_form_again(client, setup):
    client.force_login(setup["admin"])

    page = run_action(
        client, "reject_selected", [setup["first"]], post="yes", note="x" * 501
    )

    assert page.status_code == 200
    assertContains(page, "Ensure this value has at most 500 characters")
    assert statuses(setup["first"]) == [Status.PENDING]
    assert not AuditEvent.objects.exists()


def test_bulk_rejection_with_nothing_reviewable_changes_nothing(client, setup):
    client.force_login(setup["mixed"])

    response = run_action(client, "reject_selected", [setup["first"], setup["active"]])

    assert response.status_code == 302
    assert messages_of(response) == [
        "None of the selected records is pending in a country you administer, "
        "so nothing was rejected."
    ]
    assert statuses(setup["first"]) == [Status.PENDING]
    assert not AuditEvent.objects.exists()


def test_change_page_loads_the_record_once(client, setup):
    client.force_login(setup["admin"])
    record_table = f'FROM "{BeneficiaryRecord._meta.db_table}"'

    with CaptureQueriesContext(connection) as queries:
        page = client.get(url("change", setup["first"]))

    assertContains(page, "review-form")
    # Full loads of the record, leaving out the scoped permission checks.
    record_loads = [
        query["sql"]
        for query in queries.captured_queries
        if query["sql"].startswith('SELECT "records_beneficiaryrecord"."id"')
        and record_table in query["sql"]
    ]
    assert len(record_loads) == 1, record_loads
