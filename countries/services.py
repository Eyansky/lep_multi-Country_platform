from django.core.exceptions import PermissionDenied
from django.db import transaction

from accounts.access import is_operator

from .models import Country, CountryConfig


@transaction.atomic
def save_country(
    *, actor, country, workflow, requires_approval, requires_verification_reference
):
    """Persist the country and its validated configuration before enabling access."""
    if not is_operator(actor):
        raise PermissionDenied
    country.full_clean()
    active = country.is_active
    if country._state.adding:
        country.is_active = False
        country.save()
    else:
        Country.objects.select_for_update().get(pk=country.pk)
    config = CountryConfig.objects.filter(country=country).first() or CountryConfig(
        country=country
    )
    config.workflow = workflow
    config.requires_approval = requires_approval
    config.requires_verification_reference = requires_verification_reference
    config.full_clean()
    config.save()
    country.is_active = active
    country.save()
    return country


@transaction.atomic
def save_config(*, actor, config):
    if not is_operator(actor):
        raise PermissionDenied
    Country.objects.select_for_update().get(pk=config.country_id)
    config.full_clean()
    config.save()
