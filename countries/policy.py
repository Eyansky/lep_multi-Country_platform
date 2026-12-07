from django.db.models import CharField, OuterRef, Subquery, Value

from accounts.models import CountryMembership

from .apps import HQ_PERMISSION
from .models import Country
from .workflows import WORKFLOWS


def is_hq(user):
    return user.has_perm(HQ_PERMISSION)


def available_countries():
    return Country.objects.filter(is_active=True, config__workflow__in=WORKFLOWS)


def active_memberships(user):
    return CountryMembership.objects.filter(
        user_id=user.pk,
        user__is_active=True,
        is_active=True,
        country__in=available_countries(),
    )


def visible_countries(user):
    countries = available_countries()
    if is_hq(user):
        return countries
    return countries.filter(pk__in=active_memberships(user).values("country_id"))


def writable_countries(user, *, administrator=False):
    if is_hq(user):
        return Country.objects.none()
    memberships = active_memberships(user)
    if administrator:
        memberships = memberships.filter(role=CountryMembership.Role.ADMIN)
    return Country.objects.filter(pk__in=memberships.values("country_id"))


def scope_country_rows(user, queryset, *, country_field="country"):
    """Scope any operational queryset with a country foreign key before filtering."""
    return queryset.filter(**{f"{country_field}__in": visible_countries(user)})


def can_view_directory(user):
    """HQ and active local administrators may read the business directory."""
    return is_hq(user) or writable_countries(user, administrator=True).exists()


def directory_memberships(user):
    if is_hq(user):
        return scope_country_rows(user, CountryMembership.objects.all())
    return CountryMembership.objects.filter(
        country__in=writable_countries(user, administrator=True)
    )


def countries_with_roles(user):
    countries = visible_countries(user)
    if is_hq(user):
        return countries.annotate(viewer_role=Value("hq"))
    return countries.annotate(
        viewer_role=Subquery(
            active_memberships(user)
            .filter(country_id=OuterRef("pk"))
            .values("role")[:1],
            output_field=CharField(),
        )
    )
