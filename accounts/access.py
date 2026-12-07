from django.contrib.auth.models import Group
from django.db.models import Count, Exists, OuterRef

from countries.apps import HQ_GROUP, HQ_PERMISSION_CODENAME

OPERATOR_PERMISSION = "accounts.provision_platform"


def is_operator(user):
    return user.is_staff and user.has_perm(OPERATOR_PERMISSION)


def read_only_hq_groups(*, lock=False):
    """Return the canonical HQ group only while it grants read access alone."""
    groups = Group.objects.filter(name=HQ_GROUP)
    if lock:
        # GroupAdmin saves the group row before changing its permissions.
        # Hold that same row until the delegated assignment is committed.
        group = groups.select_for_update().first()
        groups = groups.filter(pk=group.pk if group is not None else None)
    return (
        groups.alias(permission_count=Count("permissions"))
        .filter(permission_count=1)
        .filter(
            permissions__content_type__app_label="countries",
            permissions__content_type__model="country",
            permissions__codename=HQ_PERMISSION_CODENAME,
        )
    )


def ordinary_accounts(queryset):
    """Exclude accounts that have privileges outside ordinary tenant access."""
    model = queryset.model
    direct_grants = model.user_permissions.through.objects.filter(
        user_id=OuterRef("pk")
    )
    other_groups = model.groups.through.objects.filter(user_id=OuterRef("pk")).exclude(
        group__in=read_only_hq_groups()
    )
    return queryset.filter(
        ~Exists(direct_grants), ~Exists(other_groups), is_superuser=False
    )


def provisionable_accounts(queryset, actor):
    if actor.is_superuser:
        return queryset
    return ordinary_accounts(queryset)
