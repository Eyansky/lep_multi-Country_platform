from types import SimpleNamespace

import pytest
from django.db import connection, transaction
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from accounts.models import CountryMembership, User
from countries.policy import directory_memberships

pytestmark = pytest.mark.django_db
Role = CountryMembership.Role
URL = reverse("api_v1:user-directory")
DENIED = {
    "error": {
        "code": "permission_denied",
        "message": "You do not have permission to perform this action.",
    }
}
ESSOS_DIRECTORY = [
    "deactivated_officer",
    "essos_admin",
    "essos_officer",
    "mixed_role",
    "regional_officer",
    "suspended_officer",
]


@pytest.fixture
def directory(make_country, make_user):
    wes = make_country("WES", "Westeros")
    ess = make_country("ESS", "Essos")
    disabled = make_country("DIS", "Disabled", is_active=False)
    unconfigured = make_country("MIS", "Unconfigured", configured=False)
    User.objects.create_superuser("operator")
    return SimpleNamespace(
        wes=wes,
        ess=ess,
        hq=make_user("headquarters", hq=True, is_staff=True),
        essos_admin=make_user("essos_admin", (ess, Role.ADMIN), is_staff=True),
        essos_officer=make_user("essos_officer", (ess, Role.OFFICER), is_staff=True),
        regional=make_user(
            "regional_officer",
            (wes, Role.OFFICER),
            (ess, Role.OFFICER),
            first_name="Regional",
            last_name="Officer",
        ),
        mixed=make_user("mixed_role", (ess, Role.ADMIN), (wes, Role.OFFICER)),
        suspended=make_user("suspended_officer", (ess, Role.OFFICER, False)),
        deactivated=make_user(
            "deactivated_officer", (ess, Role.OFFICER), is_active=False
        ),
        westeros_admin=make_user("westeros_admin", (wes, Role.ADMIN)),
        elsewhere=make_user(
            "elsewhere", (disabled, Role.ADMIN), (unconfigured, Role.ADMIN)
        ),
    )


def get(api_client, user, **params):
    api_client.force_authenticate(user=user)
    return api_client.get(URL, params)


def usernames(response):
    return [row["username"] for row in response.data["results"]]


def membership_view(response):
    return {
        row["username"]: [
            (membership["country"]["code"], membership["role"])
            for membership in row["memberships"]
        ]
        for row in response.data["results"]
    }


def test_country_admin_sees_only_memberships_in_the_administered_country(
    api_client, directory
):
    response = get(api_client, directory.essos_admin)

    assert response.status_code == 200
    assert response.data["count"] == len(ESSOS_DIRECTORY)
    assert usernames(response) == ESSOS_DIRECTORY
    assert membership_view(response) == {
        "deactivated_officer": [("ESS", Role.OFFICER)],
        "essos_admin": [("ESS", Role.ADMIN)],
        "essos_officer": [("ESS", Role.OFFICER)],
        "mixed_role": [("ESS", Role.ADMIN)],
        "regional_officer": [("ESS", Role.OFFICER)],
        "suspended_officer": [("ESS", Role.OFFICER)],
    }
    rows = {row["username"]: row for row in response.data["results"]}
    assert rows["regional_officer"] == {
        "id": directory.regional.pk,
        "username": "regional_officer",
        "display_name": "Regional Officer",
        "is_active": True,
        "memberships": [
            {
                "id": directory.regional.memberships.get(country=directory.ess).pk,
                "country": {"id": directory.ess.pk, "code": "ESS", "name": "Essos"},
                "role": "country_officer",
                "is_active": True,
            }
        ],
    }
    assert rows["essos_admin"]["display_name"] == "essos_admin"
    assert rows["deactivated_officer"]["is_active"] is False
    assert rows["suspended_officer"]["memberships"][0]["is_active"] is False


def test_mixed_role_caller_sees_only_the_country_it_administers(api_client, directory):
    response = get(api_client, directory.mixed)

    assert response.status_code == 200
    assert usernames(response) == ESSOS_DIRECTORY
    assert membership_view(response)["mixed_role"] == [("ESS", Role.ADMIN)]
    assert membership_view(response)["regional_officer"] == [("ESS", Role.OFFICER)]


def test_hq_sees_members_of_every_available_country_and_no_one_else(
    api_client, directory
):
    response = get(api_client, directory.hq)

    assert response.status_code == 200
    # Staff and superuser status, or a membership only in an unavailable
    # country, never place an account in the business directory.
    assert usernames(response) == [*ESSOS_DIRECTORY, "westeros_admin"]
    assert membership_view(response)["regional_officer"] == [
        ("ESS", Role.OFFICER),
        ("WES", Role.OFFICER),
    ]
    assert membership_view(response)["mixed_role"] == [
        ("ESS", Role.ADMIN),
        ("WES", Role.OFFICER),
    ]


def test_hq_precedence_widens_a_local_admin_to_every_available_country(
    api_client, directory, make_user
):
    hq_admin = make_user("hq_admin", (directory.ess, Role.ADMIN), hq=True)

    response = get(api_client, hq_admin)

    assert usernames(response) == sorted(
        [*ESSOS_DIRECTORY, "hq_admin", "westeros_admin"]
    )
    assert membership_view(response)["mixed_role"] == [
        ("ESS", Role.ADMIN),
        ("WES", Role.OFFICER),
    ]


def test_officers_unassigned_and_suspended_admins_are_refused(
    api_client, directory, make_user
):
    callers = (
        directory.essos_officer,
        directory.regional,
        make_user("unassigned", is_staff=True),
        make_user("suspended_admin", (directory.ess, Role.ADMIN, False)),
        directory.elsewhere,
    )
    for user in callers:
        response = get(api_client, user)
        assert response.status_code == 403, user.username
        assert response.data == DENIED

    api_client.force_authenticate(user=None)
    response = api_client.get(URL)
    assert response.status_code == 401
    assert response.data["error"]["code"] == "not_authenticated"


def test_response_exposes_no_credentials_contact_or_privilege_fields(
    api_client, directory
):
    response = get(api_client, directory.hq)

    for row in response.data["results"]:
        assert set(row) == {
            "id",
            "username",
            "display_name",
            "is_active",
            "memberships",
        }
        for membership in row["memberships"]:
            assert set(membership) == {"id", "country", "role", "is_active"}


def test_role_country_and_activity_filters_match_one_membership_row(
    api_client, directory
):
    # mixed_role is an officer only in Westeros, outside this admin's scope.
    response = get(api_client, directory.essos_admin, role="country_officer")
    assert usernames(response) == [
        "deactivated_officer",
        "essos_officer",
        "regional_officer",
        "suspended_officer",
    ]

    # mixed_role is an Essos admin and a Westeros officer, never an Essos officer.
    response = get(
        api_client, directory.hq, country=directory.ess.pk, role="country_officer"
    )
    assert "mixed_role" not in usernames(response)
    assert "regional_officer" in usernames(response)
    response = get(
        api_client, directory.hq, country=directory.wes.pk, role="country_admin"
    )
    assert usernames(response) == ["westeros_admin"]

    # An active Westeros membership does not satisfy a suspended-in-Essos filter.
    response = get(
        api_client, directory.hq, country=directory.ess.pk, membership_active="false"
    )
    assert usernames(response) == ["suspended_officer"]


def test_account_activity_is_filtered_separately_from_membership_activity(
    api_client, directory
):
    admin = directory.essos_admin
    assert usernames(get(api_client, admin, membership_active="false")) == [
        "suspended_officer"
    ]
    assert usernames(get(api_client, admin, is_active="false")) == [
        "deactivated_officer"
    ]
    assert usernames(
        get(api_client, admin, membership_active="true", is_active="true")
    ) == ["essos_admin", "essos_officer", "mixed_role", "regional_officer"]


def test_foreign_and_unknown_country_filters_reveal_nothing(api_client, directory):
    for country in (directory.wes.pk, 999_999):
        response = get(api_client, directory.essos_admin, country=country)
        assert response.status_code == 200
        assert response.data == {
            "count": 0,
            "next": None,
            "previous": None,
            "results": [],
        }


def test_search_matches_a_case_insensitive_username_prefix(api_client, directory):
    response = get(api_client, directory.hq, search="ESSOS_")
    assert usernames(response) == ["essos_admin", "essos_officer"]


def test_pagination_counts_visible_users_and_never_hidden_memberships(
    api_client, directory
):
    counts, seen, page = [], [], 1
    while page:
        response = get(api_client, directory.essos_admin, page_size=2, page=page)
        assert response.status_code == 200
        counts.append(response.data["count"])
        seen.extend(response.data["results"])
        page = page + 1 if response.data["next"] else None

    assert counts == [6, 6, 6]
    assert [row["username"] for row in seen] == ESSOS_DIRECTORY
    assert {
        membership["country"]["code"]
        for row in seen
        for membership in row["memberships"]
    } == {"ESS"}

    # HQ counts one row per person, not one per membership.
    response = get(api_client, directory.hq, page_size=1)
    assert response.data["count"] == 7
    assert len(response.data["results"]) == 1


@pytest.mark.parametrize(
    "params",
    [
        {"statuss": "active"},
        {"is_active": "maybe"},
        {"membership_active": "sometimes"},
        {"role": "lep_admin"},
        {"country": "0"},
        {"search": "x" * 151},
    ],
)
def test_invalid_or_unknown_filters_are_rejected(api_client, directory, params):
    response = get(api_client, directory.essos_admin, **params)

    assert response.status_code == 400
    assert response.data["error"]["code"] == "validation_error"
    assert set(response.data["error"]["details"]) == set(params)


def test_repeated_filters_are_rejected_instead_of_using_one_value(
    api_client, directory
):
    api_client.force_authenticate(user=directory.essos_admin)
    response = api_client.get(f"{URL}?role=country_admin&role=country_officer")

    assert response.status_code == 400
    assert response.data["error"]["details"] == {"role": ["Send this parameter once."]}


def directory_sql(api_client, user, **params):
    # A fresh instance so each request loads permissions the same way.
    api_client.force_authenticate(user=User.objects.get(pk=user.pk))
    with CaptureQueriesContext(connection) as captured:
        assert api_client.get(URL, params).status_code == 200
    return [query["sql"] for query in captured.captured_queries]


# HQ: two permission loads, the count, the page and the membership prefetch.
# A local administrator adds the check for an active administrator assignment.
@pytest.mark.parametrize("caller, expected", [("hq", 5), ("essos_admin", 6)])
def test_directory_query_count_is_fixed_whatever_its_size(
    api_client, directory, make_user, caller, expected
):
    user = getattr(directory, caller)
    assert len(directory_sql(api_client, user)) == expected

    for number in range(5):
        make_user(
            f"extra-{number}",
            (directory.ess, Role.OFFICER),
            (directory.wes, Role.OFFICER),
        )
    assert len(directory_sql(api_client, user)) == expected
    assert len(directory_sql(api_client, user, role="country_officer")) == expected


def test_directory_role_filter_reads_the_country_role_index(directory):
    if connection.vendor != "postgresql":
        pytest.skip("Inspects a PostgreSQL query plan.")
    administrators = directory_memberships(directory.essos_admin).filter(
        role=Role.ADMIN
    )

    with transaction.atomic(), connection.cursor() as cursor:
        # The test tables are tiny, so rule out a sequential scan to see which
        # index the planner would choose for a large country.
        cursor.execute("SET LOCAL enable_seqscan = off")
        plan = administrators.explain()

    assert "mem_country_role_idx" in plan
    assert "role)::text = 'country_admin'" in plan.split("mem_country_role_idx", 1)[1]


def test_directory_never_loads_credentials_or_privilege_columns(api_client, directory):
    for sql in directory_sql(api_client, directory.hq):
        for column in ("password", "email", "is_staff", "is_superuser"):
            assert f'"accounts_user"."{column}"' not in sql, column


def test_access_changes_apply_on_the_next_request(api_client, directory):
    admin = directory.essos_admin
    membership = admin.memberships.get()
    assert get(api_client, admin).status_code == 200

    membership.is_active = False
    membership.save()
    assert get(api_client, admin).status_code == 403

    membership.is_active = True
    membership.save()
    directory.ess.is_active = False
    directory.ess.save()
    assert get(api_client, admin).status_code == 403
