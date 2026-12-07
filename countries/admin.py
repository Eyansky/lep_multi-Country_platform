from django import forms
from django.contrib import admin

from accounts.admin_access import OperatorOnlyAdmin

from .admin_access import CountryScopedAdmin
from .models import AssignedCountry, Country, CountryConfig
from .services import save_config, save_country
from .workflows import DEFAULT_WORKFLOW, WORKFLOWS


class CountryForm(forms.ModelForm):
    workflow = forms.ChoiceField(choices=WORKFLOWS, initial=DEFAULT_WORKFLOW)
    requires_approval = forms.BooleanField(required=False)
    requires_verification_reference = forms.BooleanField(required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        config = getattr(self.instance, "config", None)
        if config is not None:
            for field in (
                "workflow",
                "requires_approval",
                "requires_verification_reference",
            ):
                self.initial[field] = getattr(config, field)


@admin.register(Country)
class CountryAdmin(OperatorOnlyAdmin, admin.ModelAdmin):
    form = CountryForm
    list_display = ("name", "code", "timezone", "currency", "is_active")
    search_fields = ("name", "code")

    def save_model(self, request, obj, form, change):
        save_country(
            actor=request.user,
            country=obj,
            workflow=form.cleaned_data["workflow"],
            requires_approval=form.cleaned_data["requires_approval"],
            requires_verification_reference=form.cleaned_data[
                "requires_verification_reference"
            ],
        )


@admin.register(CountryConfig)
class CountryConfigAdmin(OperatorOnlyAdmin, admin.ModelAdmin):
    readonly_fields = ("country",)
    list_display = (
        "country",
        "workflow",
        "requires_approval",
        "requires_verification_reference",
    )
    list_select_related = ("country",)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def save_model(self, request, obj, form, change):
        save_config(actor=request.user, config=obj)


@admin.register(AssignedCountry)
class AssignedCountryAdmin(CountryScopedAdmin, admin.ModelAdmin):
    fields = ("name", "code", "timezone", "currency")
    list_display = fields
    search_fields = ("name", "code")

    country_field = "pk"
