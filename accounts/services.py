from django.core.exceptions import PermissionDenied
from django.db import transaction

from core.exceptions import InvalidTransition
from countries.policy import directory_memberships, writable_countries
from records.models import AuditEvent

from .access import is_operator, provisionable_accounts
from .models import CountryMembership, MembershipChange, User

OFFICER_STATUS_ACTIONS = {
    False: "membership.suspended",
    True: "membership.reactivated",
}


def lock_active_user(user):
    """Lock an active account's row and return it fresh, or refuse.

    Membership provisioning locks this same row before it changes an
    assignment, so a business write holding it sees settled authority.
    Call inside a transaction.
    """
    if not user.is_authenticated:
        raise PermissionDenied
    locked = User.objects.select_for_update().filter(pk=user.pk, is_active=True).first()
    if locked is None:
        raise PermissionDenied
    return locked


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


@transaction.atomic
def set_officer_membership_active(*, actor, membership_id, is_active):
    """Suspend or reactivate one officer's membership in a country the actor administers.

    Only that membership's activity changes. The officer's other memberships,
    account status and global privileges stay as they are. Raises
    CountryMembership.DoesNotExist outside the actor's directory,
    PermissionDenied unless the actor administers the membership's country
    and the membership is another person's officer role, and
    InvalidTransition when the membership is already in that state.
    """
    actor = lock_active_user(actor)
    if type(membership_id) is not int:
        raise CountryMembership.DoesNotExist
    membership = (
        directory_memberships(actor)
        .select_for_update(of=("self",))
        .select_related("country")
        .filter(pk=membership_id)
        .first()
    )
    if membership is None:
        raise CountryMembership.DoesNotExist
    if (
        not writable_countries(actor, administrator=True)
        .filter(pk=membership.country_id)
        .exists()
    ):
        raise PermissionDenied
    # One membership per person and country already keeps an administrator
    # off their own officer row. The explicit check states the rule.
    if (
        membership.role != CountryMembership.Role.OFFICER
        or membership.user_id == actor.pk
    ):
        raise PermissionDenied
    if membership.is_active == is_active:
        raise InvalidTransition

    membership.is_active = is_active
    membership.save(update_fields=("is_active",))
    MembershipChange.objects.create(
        actor=actor,
        membership=membership,
        previous_role=membership.role,
        previous_active=not is_active,
        role=membership.role,
        is_active=is_active,
    )
    AuditEvent.objects.create(
        actor=actor,
        country_id=membership.country_id,
        action=OFFICER_STATUS_ACTIONS[is_active],
        object_type="country_membership",
        object_id=membership.pk,
        metadata={"user_id": membership.user_id, "role": membership.role},
    )
    return membership
