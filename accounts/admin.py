from django import forms
from django.contrib import admin
from django.contrib.auth.admin import GroupAdmin, UserAdmin
from django.contrib.auth.models import Group

from countries.admin_access import CountryScopedAdmin
from countries.policy import directory_memberships, is_hq, writable_countries

from .access import is_operator
from .admin_access import OperatorOnlyAdmin
from .models import CountryMembership, User
from .services import set_membership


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
class OperatorGroupAdmin(OperatorOnlyAdmin, GroupAdmin):
    pass


admin.site.disable_action("delete_selected")


@admin.register(CountryMembership)
class MembershipDirectoryAdmin(CountryScopedAdmin, admin.ModelAdmin):
    fields = ("user", "country", "role", "is_active")
    list_display = fields
    list_filter = (("country", admin.RelatedOnlyFieldListFilter), "role", "is_active")
    list_select_related = ("user", "country")
    search_fields = ("user__username", "country__name")

    def scope_queryset(self, request, queryset):
        return queryset.filter(pk__in=directory_memberships(request.user))

    def has_view_permission(self, request, obj=None):
        if obj is None:
            return super().has_view_permission(request) and (
                is_hq(request.user)
                or writable_countries(request.user, administrator=True).exists()
            )
        return super().has_view_permission(request, obj)
