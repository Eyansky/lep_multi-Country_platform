from .models import Country
from .policy import scope_country_rows, writable_countries


class CountryScopedAdmin:
    """Common read scope for business ModelAdmins and their related lookups."""

    country_field = "country"

    def scope_queryset(self, request, queryset):
        return scope_country_rows(
            request.user, queryset, country_field=self.country_field
        )

    def get_queryset(self, request):
        return self.scope_queryset(request, super().get_queryset(request))

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.remote_field.model == Country:
            kwargs["queryset"] = writable_countries(request.user)
        return super().formfield_for_foreignkey(db_field, request, **kwargs)

    def get_search_results(self, request, queryset, search_term):
        return super().get_search_results(
            request, self.scope_queryset(request, queryset), search_term
        )

    def has_module_permission(self, request):
        return self.has_view_permission(request)

    def has_view_permission(self, request, obj=None):
        if obj is None:
            return request.user.is_active and request.user.is_staff
        return self.get_queryset(request).filter(pk=obj.pk).exists()

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
