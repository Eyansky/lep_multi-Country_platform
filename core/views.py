from urllib.parse import urlencode

from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.views import defaults
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from core.api import error_body
from core.middleware import API_PATH_PREFIX
from countries.policy import is_hq, writable_countries
from records.models import BeneficiaryRecord
from reporting.services import (
    HEADLINE_METRICS,
    METRIC_DEFINITIONS,
    METRICS,
    country_report,
    country_summaries,
    lep_overview,
)


# Tenant figures must not stay in browser or proxy caches after sign-out.
@login_required
@never_cache
@require_safe
def dashboard(request):
    context = {"metrics": METRICS, "definitions": HEADLINE_METRICS}
    if is_hq(request.user):
        context["overview"] = lep_overview(request.user)
    else:
        context["generated_at"] = timezone.now()
        context["countries"] = list(country_summaries(request.user))
    return render(request, "core/dashboard.html", context)


@login_required
@never_cache
@require_safe
def country_dashboard(request, pk):
    report = country_report(request.user, pk)
    return render(
        request,
        "core/country_dashboard.html",
        {
            "report": report,
            "breakdowns": (
                ("By program", "Program", report.by_program),
                ("By district", "District", report.by_district),
            ),
            "metrics": METRICS,
            "definitions": METRIC_DEFINITIONS,
            "admin_links": admin_links(request.user, report.country),
        },
    )


def admin_links(user, country):
    """Django admin pages for this country that the user is allowed to open."""
    if not user.is_staff:
        return []
    records = reverse("admin:records_beneficiaryrecord_changelist")
    in_country = urlencode({"country__id__exact": country.pk})
    pending = urlencode({"status__exact": BeneficiaryRecord.Status.PENDING})
    administers = (
        writable_countries(user, administrator=True).filter(pk=country.pk).exists()
    )
    links = [
        ("View records", f"{records}?{in_country}"),
        (
            "Review pending records" if administers else "Pending records",
            f"{records}?{in_country}&{pending}",
        ),
    ]
    if writable_countries(user).filter(pk=country.pk).exists():
        register = reverse("admin:records_beneficiaryrecord_add")
        links.append(
            (
                "Register a beneficiary",
                f"{register}?{urlencode({'country': country.pk})}",
            )
        )
    if is_hq(user) or administers:
        memberships = reverse("admin:accounts_countrymembership_changelist")
        links.append(("Country memberships", f"{memberships}?{in_country}"))
    return links


def health(request):
    return JsonResponse({"status": "ok"})


def page_not_found(request, exception):
    """Unknown API paths answer in the API's error format."""
    if request.path.startswith(API_PATH_PREFIX):
        return JsonResponse(error_body("not_found"), status=404)
    return defaults.page_not_found(request, exception)


def server_error(request):
    """Errors outside the API views still answer API clients neutrally."""
    if request.path.startswith(API_PATH_PREFIX):
        return JsonResponse(error_body("server_error"), status=500)
    return defaults.server_error(request)
