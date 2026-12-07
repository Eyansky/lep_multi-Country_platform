from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import HttpResponseRedirect
from django.template.response import TemplateResponse
from django.urls import reverse

from accounts.admin_access import OperatorOnlyAdmin
from countries.admin_access import CountryScopedAdmin
from countries.policy import visible_countries, writable_countries

from .forms import ReferenceDataForm, RegistrationCountryForm, RegistrationForm
from .models import BeneficiaryRecord, District, Program
from .services import register


class ReferenceDataAdmin(OperatorOnlyAdmin, admin.ModelAdmin):
    form = ReferenceDataForm
    list_display = ("name", "country")
    list_filter = ("country",)
    list_select_related = ("country",)
    search_fields = ("name", "country__name")

    def get_readonly_fields(self, request, obj=None):
        return ("country",) if obj is not None else ()

    def has_delete_permission(self, request, obj=None):
        return False


admin.site.register(District, ReferenceDataAdmin)


@admin.register(Program)
class ProgramAdmin(ReferenceDataAdmin):
    list_display = (*ReferenceDataAdmin.list_display, "is_active")
    list_filter = (*ReferenceDataAdmin.list_filter, "is_active")


class ScopedRelatedFilter(admin.RelatedOnlyFieldListFilter):
    def has_output(self):
        # Apply an explicit filter even when only one scoped choice exists.
        return bool(self.used_parameters) or super().has_output()


@admin.register(BeneficiaryRecord)
class BeneficiaryRecordAdmin(CountryScopedAdmin, admin.ModelAdmin):
    allowed_lookups = {
        "country__id__exact",
        "district__id__exact",
        "program__id__exact",
        "status__exact",
    }
    list_display = (
        "beneficiary_reference",
        "country_name",
        "district_name",
        "program_name",
        "status",
        "registration_date",
    )
    list_filter = (
        ("country", ScopedRelatedFilter),
        ("district", ScopedRelatedFilter),
        ("program", ScopedRelatedFilter),
        "status",
    )
    list_select_related = (
        "country",
        "district",
        "program",
        "created_by",
        "reviewed_by",
    )
    search_fields = ("beneficiary_reference",)
    readonly_fields = fields = (
        *list_display,
        "verification",
        "registered_by",
        "reviewed_by_username",
        "reviewed_at",
        "is_imported",
    )

    def lookup_allowed(self, lookup, value, request=None):
        return lookup in self.allowed_lookups

    @admin.display(description="Country", ordering="country__name")
    def country_name(self, record):
        return record.country.name

    @admin.display(description="District", ordering="district__name")
    def district_name(self, record):
        return record.district.name

    @admin.display(description="Program", ordering="program__name")
    def program_name(self, record):
        return record.program.name

    @admin.display(description="Verification reference")
    def verification(self, record):
        return "Provided" if record.has_verification_reference else "Not provided"

    @admin.display(description="Registered by")
    def registered_by(self, record):
        return record.created_by.get_username()

    @admin.display(description="Reviewed by")
    def reviewed_by_username(self, record):
        return record.reviewed_by and record.reviewed_by.get_username()

    def has_module_permission(self, request):
        return (
            super().has_module_permission(request)
            and visible_countries(request.user).exists()
        )

    def has_add_permission(self, request):
        return (
            request.user.is_active
            and request.user.is_staff
            and writable_countries(request.user).exists()
        )

    def add_view(self, request, form_url="", extra_context=None):
        if not self.has_add_permission(request):
            raise PermissionDenied
        request.current_app = self.admin_site.name
        countries = writable_countries(request.user)
        is_post = request.method == "POST"
        selection_data = request.POST if is_post else request.GET
        selection = RegistrationCountryForm(
            countries,
            data=selection_data if is_post or "country" in selection_data else None,
        )
        multiple_countries = len(countries[:2]) > 1
        country = None
        if selection.is_bound:
            if selection.is_valid():
                country = selection.cleaned_data["country"]
            elif is_post:
                raise PermissionDenied
        elif not multiple_countries:
            country = countries.first()

        form = None
        if country is not None:
            form = RegistrationForm(country, data=request.POST if is_post else None)
            if is_post and form.is_valid():
                try:
                    record = register(
                        actor=request.user,
                        country_id=country.pk,
                        district_id=form.cleaned_data["district"].pk,
                        program_id=form.cleaned_data["program"].pk,
                        beneficiary_reference=form.cleaned_data[
                            "beneficiary_reference"
                        ],
                        registration_date=form.cleaned_data["registration_date"],
                        verification_reference=form.cleaned_data[
                            "verification_reference"
                        ],
                    )
                except ValidationError as error:
                    form.add_error(None, error)
                else:
                    self.message_user(
                        request, "Beneficiary record registered.", messages.SUCCESS
                    )
                    return HttpResponseRedirect(
                        reverse(
                            "admin:records_beneficiaryrecord_change", args=(record.pk,)
                        )
                    )
        return TemplateResponse(
            request,
            "admin/records/beneficiaryrecord/register.html",
            {
                **self.admin_site.each_context(request),
                **(extra_context or {}),
                "title": "Register a beneficiary",
                "multiple_countries": multiple_countries,
                "country": country,
                "form": form if country is not None else selection,
            },
        )
