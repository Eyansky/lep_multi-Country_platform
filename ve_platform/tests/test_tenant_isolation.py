"""Tenant isolation across every caller and entry point, on the seeded demo.

The API acceptance table covers the four demo roles. This module adds an
account with no assignment and an account deactivated after signing in, and
runs the business admin pages (changelist, filters, change, history,
autocomplete and actions) for every kind of caller.
"""

import re

import pytest
from django.contrib.admin.models import LogEntry
from django.test import Client
from django.urls import reverse
from pytest_django.asserts import assertContains, assertNotContains
from rest_framework.test import APIClient

from accounts.models import CountryMembership, MembershipChange, User
from records.models import AuditEvent, BeneficiaryRecord

from .test_api_acceptance import registration

pytestmark = pytest.mark.django_db
Status = BeneficiaryRecord.Status

RECORDS = "records_beneficiaryrecord"
MEMBERSHIPS = "accounts_countrymembership"
COUNTRIES = "countries_assignedcountry"

# Countries whose rows each caller may see on each admin page. None: the page
# itself is refused.
ADMIN_SCOPE = {
    "lep_admin": {
        RECORDS: {"ESS", "ULT", "WES"},
        MEMBERSHIPS: {"ESS", "ULT", "WES"},
        COUNTRIES: {"ESS", "ULT", "WES"},
    },
    "essos_admin": {RECORDS: {"ESS"}, MEMBERSHIPS: {"ESS"}, COUNTRIES: {"ESS"}},
    "essos_officer": {RECORDS: {"ESS"}, MEMBERSHIPS: None, COUNTRIES: {"ESS"}},
    "mixed_role": {
        RECORDS: {"ESS", "WES"},
        # Its Westeros role is officer, so only Essos is in its directory.
        MEMBERSHIPS: {"ESS"},
        COUNTRIES: {"ESS", "WES"},
    },
    "unassigned": {RECORDS: set(), MEMBERSHIPS: None, COUNTRIES: set()},
}


@pytest.fixture
def demo(seeded_demo, demo_password):
    User.objects.create_user("unassigned", password=demo_password, is_staff=True)
    pending = BeneficiaryRecord.objects.filter(
        country=seeded_demo["ESS"], status=Status.PENDING
    ).first()
    return {
        "countries": seeded_demo,
        "password": demo_password,
        "pending": pending,
        # One object per admin page in each country, by country code.
        "objects": {
            RECORDS: {
                code: BeneficiaryRecord.objects.filter(country=country).first()
                for code, country in seeded_demo.items()
            },
            MEMBERSHIPS: {
                code: CountryMembership.objects.filter(country=country).first()
                for code, country in seeded_demo.items()
            },
            COUNTRIES: seeded_demo,
        },
    }


def signed_in(username, password):
    client = Client()
    assert client.login(username=username, password=password)
    return client


def admin_url(page, name, obj=None):
    return reverse(f"admin:{page}_{name}", args=[] if obj is None else [obj.pk])


def unchanged_state():
    return {
        "records": list(BeneficiaryRecord.objects.order_by("pk").values()),
        "memberships": list(CountryMembership.objects.order_by("pk").values()),
        "audit": list(AuditEvent.objects.order_by("pk").values()),
        "membership_history": list(MembershipChange.objects.order_by("pk").values()),
        "admin_history": list(LogEntry.objects.order_by("pk").values()),
    }


def assert_changelist_rows(client, url, expected_ids, **filters):
    first_page = client.get(url, filters)
    assert first_page.status_code == 200
    changelist = first_page.context["cl"]
    assert changelist.result_count == len(expected_ids)

    row_link = re.compile(rf'href="{re.escape(url)}(\d+)/change/(?:\?[^"]*)?"')
    rendered = []
    for number in changelist.paginator.page_range:
        page = first_page if number == 1 else client.get(url, {**filters, "p": number})
        assert page.status_code == 200
        ids = [int(pk) for pk in row_link.findall(page.content.decode())]
        assert ids == [row.pk for row in page.context["cl"].result_list]
        rendered.extend(ids)
    assert sorted(rendered) == sorted(expected_ids)
    return first_page


def test_admin_pages_show_each_caller_only_its_countries(demo, subtests):
    countries = demo["countries"]
    for username, pages in ADMIN_SCOPE.items():
        client = signed_in(username, demo["password"])
        for page, visible in pages.items():
            objects = demo["objects"][page]
            with subtests.test(caller=username, page=page):
                url = admin_url(page, "changelist")
                if visible is None:
                    assert client.get(url).status_code == 403
                    for obj in objects.values():
                        assert (
                            client.get(admin_url(page, "change", obj)).status_code
                            == 403
                        )
                        history = client.get(admin_url(page, "history", obj))
                        assert history.status_code == 302
                        assert history.url == reverse("admin:index")
                    continue

                expected = type(next(iter(objects.values()))).objects.filter(
                    **(
                        {"code__in": visible}
                        if page == COUNTRIES
                        else {"country__code__in": visible}
                    )
                )
                first_page = assert_changelist_rows(
                    client, url, list(expected.values_list("pk", flat=True))
                )
                for code, obj in objects.items():
                    for view in ("change", "history"):
                        response = client.get(admin_url(page, view, obj))
                        if code in visible:
                            assert response.status_code == 200, (code, view)
                        else:
                            # The standard "doesn't exist" redirect, the same
                            # as for an ID that was never used.
                            assert response.status_code == 302, (code, view)
                            assert response.url == reverse("admin:index")
                if page != COUNTRIES:
                    filter_choices = re.findall(
                        r"country__id__exact=(\d+)", first_page.content.decode()
                    )
                    # Django hides the filter when there is only one country choice.
                    assert {int(pk) for pk in filter_choices} == (
                        {countries[code].pk for code in visible}
                        if len(visible) > 1
                        else set()
                    )
                    for code in ("ESS", "ULT"):
                        ids = expected.filter(country__code=code).values_list(
                            "pk", flat=True
                        )
                        assert_changelist_rows(
                            client,
                            url,
                            list(ids),
                            country__id__exact=countries[code].pk,
                        )


def test_autocomplete_lists_no_country_or_reference_data(demo, subtests):
    lookups = [
        ("records", "beneficiaryrecord", "country"),
        ("records", "beneficiaryrecord", "district"),
        ("records", "beneficiaryrecord", "program"),
        ("accounts", "countrymembership", "country"),
        ("accounts", "countrymembership", "user"),
    ]
    for username in ADMIN_SCOPE:
        client = signed_in(username, demo["password"])
        for app_label, model_name, field_name in lookups:
            with subtests.test(caller=username, field=f"{model_name}.{field_name}"):
                response = client.get(
                    reverse("admin:autocomplete"),
                    {
                        "app_label": app_label,
                        "model_name": model_name,
                        "field_name": field_name,
                        "term": "",
                    },
                )
                assert response.status_code == 403


def test_admin_actions_on_foreign_rows_change_nothing(demo, subtests):
    ulthos = demo["countries"]["ULT"]
    # A pending Ulthos record and an Ulthos officer, outside every local scope.
    record = BeneficiaryRecord.objects.filter(country=ulthos).first()
    BeneficiaryRecord.objects.filter(pk=record.pk).update(status=Status.PENDING)
    officer = CountryMembership.objects.get(
        country=ulthos, role=CountryMembership.Role.OFFICER
    )
    before = unchanged_state()

    for username in ADMIN_SCOPE:
        client = signed_in(username, demo["password"])
        for page, action, target in (
            (RECORDS, "approve_selected", record),
            (RECORDS, "reject_selected", record),
            (MEMBERSHIPS, "suspend_selected", officer),
        ):
            with subtests.test(caller=username, action=action):
                data = {"action": action, "_selected_action": [target.pk]}
                if action == "reject_selected":
                    data["post"] = "yes"
                response = client.post(admin_url(page, "changelist"), data)
                if ADMIN_SCOPE[username][page] is None:
                    assert response.status_code == 403
                elif username in {"essos_admin", "mixed_role"}:
                    assert response.status_code == 302
                else:
                    assert response.status_code == 200
                assert unchanged_state() == before


def test_bulk_rejection_shows_and_changes_only_the_authorized_selection(demo):
    client = signed_in("essos_admin", demo["password"])
    local_record = demo["pending"]
    foreign_record = demo["objects"][RECORDS]["ULT"]
    BeneficiaryRecord.objects.filter(pk=foreign_record.pk).update(status=Status.PENDING)
    url = admin_url(RECORDS, "changelist")
    data = {
        "action": "reject_selected",
        "_selected_action": [local_record.pk, foreign_record.pk],
    }
    before = unchanged_state()

    confirmation = client.post(url, data)
    assert confirmation.status_code == 200
    assert [record.pk for record in confirmation.context["records"]] == [
        local_record.pk
    ]
    assertContains(confirmation, local_record.beneficiary_reference)
    assertNotContains(confirmation, foreign_record.beneficiary_reference)
    assertNotContains(
        confirmation, f'name="_selected_action" value="{foreign_record.pk}"'
    )
    assert unchanged_state() == before

    assert client.post(url, {**data, "post": "yes"}).status_code == 302
    local_record.refresh_from_db()
    foreign_record.refresh_from_db()
    assert local_record.status == Status.REJECTED
    assert foreign_record.status == Status.PENDING
    audit = AuditEvent.objects.get(action="record.rejected")
    assert (audit.object_id, audit.country_id, audit.actor.username) == (
        local_record.pk,
        local_record.country_id,
        "essos_admin",
    )
    after = unchanged_state()
    assert after["audit"][:-1] == before["audit"]
    assert after["audit"][-1]["id"] == audit.pk
    assert after["admin_history"][:-1] == before["admin_history"]
    assert after["admin_history"][-1]["object_id"] == str(local_record.pk)
    assert after["memberships"] == before["memberships"]
    assert after["membership_history"] == before["membership_history"]
    assert [row for row in after["records"] if row["id"] != local_record.pk] == [
        row for row in before["records"] if row["id"] != local_record.pk
    ]


def test_an_unassigned_account_sees_nothing_and_changes_nothing(
    demo, bearer, api_client
):
    countries = demo["countries"]
    token = bearer("unassigned")
    before = unchanged_state()
    regional = CountryMembership.objects.get(
        user__username="regional_officer", country=countries["ESS"]
    )

    def get(name, *args):
        return api_client.get(reverse(f"api_v1:{name}", args=args), **token)

    def post(name, *args, body=None):
        return api_client.post(
            reverse(f"api_v1:{name}", args=args), body, format="json", **token
        )

    listed = get("country-list")
    records = get("record-list")
    assert (listed.status_code, listed.data["count"]) == (200, 0)
    assert (records.status_code, records.data["count"]) == (200, 0)
    assert listed.data["results"] == records.data["results"] == []
    for response, status in (
        (get("country-detail", countries["WES"].pk), 404),
        (get("dashboard"), 403),
        (get("country-dashboard", countries["ESS"].pk), 404),
        (get("user-directory"), 403),
        (get("record-detail", demo["pending"].pk), 404),
        (post("record-list", body=registration(countries["ESS"], "ESS-NONE-1")), 403),
        (post("record-approve", demo["pending"].pk), 404),
        (post("record-reject", demo["pending"].pk), 404),
        (post("membership-suspend", regional.pk), 403),
        (post("membership-reactivate", regional.pk), 403),
    ):
        assert response.status_code == status
        assert set(response.data) == {"error"}
    assert unchanged_state() == before


def test_deactivation_and_reactivation_apply_to_existing_credentials(
    demo, bearer, api_client
):
    countries = demo["countries"]
    token = bearer("essos_admin")
    session = signed_in("essos_admin", demo["password"])
    session_key = session.session.session_key
    assert api_client.get(reverse("api_v1:record-list"), **token).status_code == 200
    assert session.get(admin_url(RECORDS, "changelist")).status_code == 200
    User.objects.filter(username="essos_admin").update(is_active=False)
    before = unchanged_state()
    regional = CountryMembership.objects.get(
        user__username="regional_officer", country=countries["ESS"]
    )

    requests = [
        ("get", "country-list", ()),
        ("get", "country-detail", (countries["ESS"].pk,)),
        ("get", "record-list", ()),
        ("get", "record-detail", (demo["pending"].pk,)),
        ("get", "dashboard", ()),
        ("get", "country-dashboard", (countries["ESS"].pk,)),
        ("get", "user-directory", ()),
        ("post", "record-list", ()),
        ("post", "record-approve", (demo["pending"].pk,)),
        ("post", "record-reject", (demo["pending"].pk,)),
        ("post", "membership-suspend", (regional.pk,)),
        ("post", "membership-reactivate", (regional.pk,)),
    ]
    for method, name, args in requests:
        body = (
            registration(countries["ESS"], "ESS-GONE-1") if method == "post" else None
        )
        response = getattr(APIClient(), method)(
            reverse(f"api_v1:{name}", args=args), body, format="json", **token
        )
        assert response.status_code == 401, name
        assert response.data["error"]["code"] == "authentication_failed", name

    for page in (RECORDS, MEMBERSHIPS, COUNTRIES):
        obj = demo["objects"][page]["ESS"]
        for url in (
            admin_url(page, "changelist"),
            admin_url(page, "change", obj),
            admin_url(page, "history", obj),
        ):
            response = session.get(url)
            assert response.status_code == 302
            assert response.url.startswith(reverse("admin:login"))
    assert unchanged_state() == before

    User.objects.filter(username="essos_admin").update(is_active=True)
    assert session.session.session_key == session_key
    assert session.get(admin_url(RECORDS, "changelist")).status_code == 200
    assert api_client.get(reverse("api_v1:record-list"), **token).status_code == 200
