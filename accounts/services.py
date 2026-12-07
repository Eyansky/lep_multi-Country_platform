from django.core.exceptions import PermissionDenied
from django.db import transaction

from .access import is_operator, provisionable_accounts
from .models import CountryMembership, MembershipChange, User


@transaction.atomic
def set_membership(*, actor, user, country, role, is_active=True):
    """Set one assignment and record its change in the same transaction."""
    if not is_operator(actor):
        raise PermissionDenied
    target = User.objects.filter(pk=user.pk)
    target.select_for_update().get()
    if not provisionable_accounts(target, actor).exists():
        raise PermissionDenied
    membership = CountryMembership.objects.filter(user=user, country=country).first()
    if membership is None:
        membership = CountryMembership(user=user, country=country)
        previous_role, previous_active = "", None
    else:
        previous_role, previous_active = membership.role, membership.is_active

    membership.role = role
    membership.is_active = is_active
    membership.full_clean()
    if (membership.role, membership.is_active) != (previous_role, previous_active):
        membership.save()
        MembershipChange.objects.create(
            actor=actor,
            membership=membership,
            previous_role=previous_role,
            previous_active=previous_active,
            role=membership.role,
            is_active=membership.is_active,
        )
    return membership
