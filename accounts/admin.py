from django import forms
from django.contrib import admin
from django.contrib.auth.admin import GroupAdmin, UserAdmin
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied
from django.db import router, transaction
from django.urls import reverse
from django.utils.html import format_html
from django.utils.translation import ngettext
from rest_framework_simplejwt.token_blacklist.models import (
    BlacklistedToken,
    OutstandingToken,
)

from core.admin import apply_to_selected
from core.exceptions import InvalidTransition
from countries.admin_access import CountryScopedAdmin, ScopedRelatedFilter
from countries.policy import (
    can_view_directory,
    directory_memberships,
    writable_countries,
)

from .access import is_operator, provisionable_accounts, read_only_hq_groups
from .admin_access import OperatorOnlyAdmin
from .models import CountryMembership, User
from .services import set_membership, set_officer_membership_active

PRIVILEGE_FIELDS = frozenset({"is_superuser", "user_permissions"})


class MembershipForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            self.fields["country"].disabled = True


class MembershipInline(admin.TabularInline):
    model = CountryMembership
    form = MembershipForm
    fields = ("country", "role", "is_active")
    verbose_name = "Country assignment"
    verbose_name_plural = "Country assignments"
    can_delete = False
    extra = 1

    def has_view_permission(self, request, obj=None):
        return is_operator(request.user)

    def has_add_permission(self, request, obj=None):
        return is_operator(request.user)

    def has_change_permission(self, request, obj=None):
        return is_operator(request.user)


@admin.register(User)
class OperatorUserAdmin(OperatorOnlyAdmin, UserAdmin):
    def get_queryset(self, request):
        return provisionable_accounts(super().get_queryset(request), request.user)

    def get_object(self, request, object_id, from_field=None):
        user = super().get_object(request, object_id, from_field)
        if (
            user is None
            or not getattr(request, "_lock_provisioned_account", False)
            or not is_operator(request.user)
        ):
            return user

        # Recheck in a fresh query after the lock. Another editor may have
        # granted privileges while this request was waiting for the same row.
        target = self.model.objects.using(user._state.db).filter(pk=user.pk)
        target.select_for_update().first()
        return provisionable_accounts(target, request.user).first()

    def get_fieldsets(self, request, obj=None):
        fieldsets = super().get_fieldsets(request, obj)
        if request.user.is_superuser:
            return fieldsets
        return [
            (
                name,
                {
                    **options,
                    "fields": tuple(
                        field
                        for field in options["fields"]
                        if field not in PRIVILEGE_FIELDS
                    ),
                },
            )
            for name, options in fieldsets
        ]

    def formfield_for_manytomany(self, db_field, request, **kwargs):
        if db_field.name == "groups" and not request.user.is_superuser:
            kwargs["queryset"] = read_only_hq_groups(lock=request.method == "POST")
        return super().formfield_for_manytomany(db_field, request, **kwargs)

    def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
        request._lock_provisioned_account = request.method == "POST"
        if request.method == "POST" and not request.user.is_superuser:
            restricted = (
                PRIVILEGE_FIELDS
                if object_id is not None
                else PRIVILEGE_FIELDS | {"groups"}
            )
            if not restricted.isdisjoint(request.POST):
                raise PermissionDenied
        return super().changeform_view(request, object_id, form_url, extra_context)

    def delete_view(self, request, object_id, extra_context=None):
        request._lock_provisioned_account = request.method == "POST"
        return super().delete_view(request, object_id, extra_context)

    def user_change_password(self, request, id, form_url=""):
        # Django wraps the account change and delete views in transactions.
        # The separate password editor needs the same lock through its write.
        request._lock_provisioned_account = request.method == "POST"
        with transaction.atomic(using=router.db_for_write(self.model)):
            return super().user_change_password(request, id, form_url)

    def get_inlines(self, request, obj=None):
        return [MembershipInline] if obj is not None else []

    def save_formset(self, request, form, formset, change):
        for membership in formset.save(commit=False):
            set_membership(
                actor=request.user,
                user=form.instance,
                country=membership.country,
                role=membership.role,
                is_active=membership.is_active,
            )


admin.site.unregister(Group)


@admin.register(Group)
class SuperuserGroupAdmin(GroupAdmin):
    def has_view_permission(self, request, obj=None):
        return request.user.is_superuser

    has_module_permission = has_view_permission
    has_add_permission = has_view_permission
    has_change_permission = has_view_permission
    has_delete_permission = has_view_permission


admin.site.disable_action("delete_selected")


@admin.register(CountryMembership)
class MembershipDirectoryAdmin(CountryScopedAdmin, admin.ModelAdmin):
    fields = ("member_username", "assigned_country", "role", "is_active")
    readonly_fields = ("member_username", "assigned_country")
    list_display = ("user", "country", "role", "is_active")
    list_filter = (("country", ScopedRelatedFilter), "role", "is_active")
    list_select_related = ("user", "country")
    search_fields = ("user__username", "country__name")
    actions = ("suspend_selected", "reactivate_selected")

    @admin.display(description="User")
    def member_username(self, membership):
        return membership.user.get_username()

    @admin.display(description="Country")
    def assigned_country(self, membership):
        url = reverse(
            "admin:countries_assignedcountry_change",
            args=[membership.country_id],
            current_app=self.admin_site.name,
        )
        return format_html('<a href="{}">{}</a>', url, membership.country)

    def scope_queryset(self, request, queryset):
        return queryset.filter(pk__in=directory_memberships(request.user))

    def has_view_permission(self, request, obj=None):
        if obj is None:
            return super().has_view_permission(request) and can_view_directory(
                request.user
            )
        return super().has_view_permission(request, obj)

    def has_manage_officers_permission(self, request):
        """Show officer actions only to an active local administrator."""
        return (
            request.user.is_active
            and request.user.is_staff
            and writable_countries(request.user, administrator=True).exists()
        )

    def change_officer_status(self, request, queryset, is_active):
        verb = "Reactivated" if is_active else "Suspended"
        state = "active" if is_active else "suspended"

        def changed(count):
            return ngettext(
                "%(verb)s %(count)d officer membership.",
                "%(verb)s %(count)d officer memberships.",
                count,
            ) % {"verb": verb, "count": count}

        def skipped(count):
            return ngettext(
                "Skipped %(count)d membership: only another person's officer "
                "membership in a country you administer can change, and it "
                "must not already be %(state)s.",
                "Skipped %(count)d memberships: only another person's officer "
                "membership in a country you administer can change, and it "
                "must not already be %(state)s.",
                count,
            ) % {"count": count, "state": state}

        apply_to_selected(
            self,
            request,
            queryset,
            lambda membership_id: set_officer_membership_active(
                actor=request.user, membership_id=membership_id, is_active=is_active
            ),
            refusals=(
                CountryMembership.DoesNotExist,
                PermissionDenied,
                InvalidTransition,
            ),
            done_message=changed,
            skipped_message=skipped,
            change_message=verb,
        )

    @admin.action(
        description="Suspend selected officer memberships",
        permissions=("manage_officers",),
    )
    def suspend_selected(self, request, queryset):
        self.change_officer_status(request, queryset, is_active=False)

    @admin.action(
        description="Reactivate selected officer memberships",
        permissions=("manage_officers",),
    )
    def reactivate_selected(self, request, queryset):
        self.change_officer_status(request, queryset, is_active=True)


# These pages would display raw refresh tokens. Access is withdrawn by
# deactivating the account or suspending a membership instead.
admin.site.unregister(OutstandingToken)
admin.site.unregister(BlacklistedToken)
