from django.contrib import admin, messages
from django.contrib.admin import helpers
from django.contrib.admin.utils import unquote
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import HttpResponseNotAllowed, HttpResponseRedirect
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils.translation import ngettext

from accounts.admin_access import OperatorOnlyAdmin
from core.admin import apply_to_selected
from core.exceptions import InvalidTransition
from countries.admin_access import CountryScopedAdmin
from countries.policy import visible_countries, writable_countries

from .forms import (
    ReferenceDataForm,
    RegistrationCountryForm,
    RegistrationForm,
    ReviewNoteForm,
)
from .models import AuditEvent, BeneficiaryRecord, District, Program
from .services import (
    REVIEW_NOTE_MAX_LENGTH,
    REVIEW_OUTCOMES,
    ReviewDecision,
    register,
    review_record,
)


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
    actions = ("approve_selected", "reject_selected")
    change_form_template = "admin/records/beneficiaryrecord/change_form.html"
    readonly_fields = fields = (
        *list_display,
        "verification",
        "registered_by",
        "reviewed_by_username",
        "reviewed_at",
        "review_note",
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

    @admin.display(description="Review note")
    def review_note(self, record):
        if record.reviewed_at is None:
            return "Not reviewed yet"
        # The note is kept with the review's audit event, not on the record.
        metadata = (
            AuditEvent.objects.filter(
                country_id=record.country_id,
                object_type="beneficiary_record",
                object_id=record.pk,
                action__in=[action for _, action in REVIEW_OUTCOMES.values()],
            )
            .order_by("-pk")
            .values_list("metadata", flat=True)
            .first()
        )
        return (metadata or {}).get("note") or "No note"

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

    def has_review_permission(self, request):
        """Show review actions only to an active local administrator."""
        return (
            request.user.is_active
            and request.user.is_staff
            and writable_countries(request.user, administrator=True).exists()
        )

    def can_review(self, request, record):
        return (
            record.status == BeneficiaryRecord.Status.PENDING
            and writable_countries(request.user, administrator=True)
            .filter(pk=record.country_id)
            .exists()
        )

    def review_selected(self, request, queryset, decision, note=""):
        def reviewed(count):
            return ngettext(
                "%(verb)s %(count)d record.", "%(verb)s %(count)d records.", count
            ) % {"verb": decision.label, "count": count}

        def skipped(count):
            return ngettext(
                "Skipped %(count)d record that is not pending or not in a "
                "country you administer.",
                "Skipped %(count)d records that are not pending or not in a "
                "country you administer.",
                count,
            ) % {"count": count}

        apply_to_selected(
            self,
            request,
            queryset,
            lambda record_id: review_record(
                actor=request.user, record_id=record_id, decision=decision, note=note
            ),
            refusals=(
                BeneficiaryRecord.DoesNotExist,
                PermissionDenied,
                InvalidTransition,
            ),
            done_message=reviewed,
            skipped_message=skipped,
            change_message=decision.label,
        )

    @admin.action(
        description="Approve selected pending records", permissions=("review",)
    )
    def approve_selected(self, request, queryset):
        self.review_selected(request, queryset, ReviewDecision.APPROVE)

    @admin.action(
        description="Reject selected pending records", permissions=("review",)
    )
    def reject_selected(self, request, queryset):
        """Reject after a confirmation page, because rejection is final."""
        form = ReviewNoteForm(request.POST if "post" in request.POST else None)
        if form.is_valid():
            self.review_selected(
                request, queryset, ReviewDecision.REJECT, form.cleaned_data["note"]
            )
            return None
        reviewable = (
            queryset.filter(
                status=BeneficiaryRecord.Status.PENDING,
                country__in=writable_countries(request.user, administrator=True),
            )
            .select_related("country")
            .order_by("beneficiary_reference", "pk")
        )
        records = list(reviewable)
        if not records:
            self.message_user(
                request,
                "None of the selected records is pending in a country you "
                "administer, so nothing was rejected.",
                messages.WARNING,
            )
            return None
        return TemplateResponse(
            request,
            "admin/records/beneficiaryrecord/reject_confirmation.html",
            {
                **self.admin_site.each_context(request),
                "title": "Reject records?",
                "opts": self.opts,
                "records": records,
                "left_unchanged": queryset.count() - len(records),
                "form": form,
                "action_checkbox_name": helpers.ACTION_CHECKBOX_NAME,
            },
        )

    def get_urls(self):
        info = self.opts.app_label, self.opts.model_name
        review_urls = [
            path(
                f"<path:object_id>/{decision}/",
                self.admin_site.admin_view(self.review_view),
                {"decision": decision},
                name="{}_{}_{}".format(*info, decision),
            )
            for decision in ReviewDecision
        ]
        # Before the catch-all that redirects unknown object URLs.
        return review_urls + super().get_urls()

    def review_view(self, request, object_id, decision):
        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        record = self.get_object(request, unquote(object_id))
        if record is None:
            # Django's own change and delete views redirect a missing object
            # this way; reuse it so the message matches theirs.
            return self._get_obj_does_not_exist_redirect(request, self.opts, object_id)
        change_url = reverse(
            "admin:records_beneficiaryrecord_change",
            args=(record.pk,),
            current_app=self.admin_site.name,
        )
        try:
            review_record(
                actor=request.user,
                record_id=record.pk,
                decision=decision,
                note=request.POST.get("note", ""),
            )
        except InvalidTransition:
            self.message_user(
                request,
                "This record has already been reviewed.",
                messages.ERROR,
            )
        except ValidationError as error:
            for message in error.messages:
                self.message_user(request, message, messages.ERROR)
        else:
            self.log_change(request, record, decision.label)
            self.message_user(request, f"{decision.label} {record}.", messages.SUCCESS)
        return HttpResponseRedirect(change_url)

    def render_change_form(
        self, request, context, add=False, change=False, form_url="", obj=None
    ):
        # The change view already loaded the record; reuse it for the panel.
        if obj is not None and self.can_review(request, obj):
            context["review_urls"] = {
                decision: reverse(
                    f"admin:records_beneficiaryrecord_{decision}",
                    args=(obj.pk,),
                    current_app=self.admin_site.name,
                )
                for decision in ReviewDecision
            }
            context["review_note_max_length"] = REVIEW_NOTE_MAX_LENGTH
        return super().render_change_form(request, context, add, change, form_url, obj)
