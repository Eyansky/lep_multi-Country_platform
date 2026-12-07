from django import forms
from django.db import router

from countries.models import Country

from .models import District, Program, validate_reference
from .services import REVIEW_NOTE_MAX_LENGTH


class ReferenceDataForm(forms.ModelForm):
    def clean(self):
        cleaned_data = super().clean()
        instance = self.instance
        country = cleaned_data.get("country")
        country_id = (
            country.pk if instance._state.adding and country else instance.country_id
        )
        if country_id is None or "name" not in cleaned_data:
            return cleaned_data

        # The admin holds its write transaction open through validation and save.
        model = type(instance)
        database = router.db_for_write(model)
        Country.objects.using(database).select_for_update().get(pk=country_id)
        names = model.objects.using(database).filter(
            country_id=country_id, name=cleaned_data["name"]
        )
        if names.exclude(pk=instance.pk).exists():
            self.add_error("name", "This name is already in use in this country.")
        return cleaned_data


class RegistrationCountryForm(forms.Form):
    country = forms.ModelChoiceField(
        queryset=Country.objects.none(),
        empty_label="Select a country",
        error_messages={
            "invalid_choice": "Choose a country where you can register beneficiaries."
        },
    )

    def __init__(self, countries, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["country"].queryset = countries


class RegistrationForm(forms.Form):
    beneficiary_reference = forms.CharField(
        max_length=40,
        validators=[validate_reference],
        help_text="Use 3–40 letters, digits or hyphens.",
    )
    district = forms.ModelChoiceField(
        queryset=District.objects.none(),
        error_messages={"invalid_choice": "Choose a district in this country."},
    )
    program = forms.ModelChoiceField(
        queryset=Program.objects.none(),
        error_messages={"invalid_choice": "Choose an active program in this country."},
    )
    registration_date = forms.DateField(
        widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
        help_text="Use the date in the country of registration.",
    )
    verification_reference = forms.CharField(
        max_length=64, required=False, widget=forms.PasswordInput
    )

    def __init__(self, country, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["district"].queryset = District.objects.filter(country=country)
        self.fields["program"].queryset = Program.objects.filter(
            country=country, is_active=True
        )
        verification = self.fields["verification_reference"]
        verification.required = country.config.requires_verification_reference
        if not verification.required:
            verification.label = "Verification reference (optional)"


class ReviewNoteForm(forms.Form):
    note = forms.CharField(
        label="Note (optional)",
        max_length=REVIEW_NOTE_MAX_LENGTH,
        required=False,
        widget=forms.Textarea(attrs={"rows": 3, "cols": 60}),
        help_text=(
            f"Up to {REVIEW_NOTE_MAX_LENGTH} characters, saved with each "
            "record's audit trail."
        ),
    )
