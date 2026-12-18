"""
Personnel app forms.

Small forms used by views that need validation beyond raw POST parsing.
"""

from datetime import date

from django import forms
from django.contrib.auth import get_user_model
from django.utils.translation import gettext_lazy as _

from civil_defence_app.personnel.models import AADHAAR_VALIDATOR
from civil_defence_app.personnel.models import Soi
from civil_defence_app.personnel.models import Volunteer
from civil_defence_app.personnel.models import normalize_aadhaar
from civil_defence_app.personnel.permissions import can_create_office_duty
from civil_defence_app.personnel.permissions import is_personnel_admin
from civil_defence_app.personnel.volunteer_scope import is_volunteer_selection_admin
from civil_defence_app.units.models import Unit
from civil_defence_app.users.models import UserRole


class OfficeDutyMonthlySelectorForm(forms.Form):
    """
    Shared unit / year / month selectors for CSV download and upload.

    Admins must pick a unit; UICs use a hidden field fixed to their unit.
    Create authorization matches incident dispatch: ADMIN any unit, UIC own unit.
    """

    year = forms.IntegerField(
        min_value=2000,
        max_value=2100,
        label="Year",
        widget=forms.NumberInput(attrs={"class": "form-control"}),
    )
    month = forms.TypedChoiceField(
        choices=[(m, m) for m in range(1, 13)],
        coerce=int,
        label="Month",
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    unit = forms.ModelChoiceField(
        queryset=Unit.objects.none(),
        required=False,
        label="Unit",
        empty_label=None,
        widget=forms.Select(attrs={"class": "form-select"}),
    )

    def __init__(self, *args, user=None, **kwargs):
        self._user = user
        super().__init__(*args, **kwargs)
        # Application ADMIN role — not Django is_superuser — unlocks unit choice.
        if is_personnel_admin(user):
            self.fields["unit"].queryset = Unit.objects.order_by("name")
            self.fields["unit"].required = True
        else:
            self.fields["unit"].widget = forms.HiddenInput()
            self.fields["unit"].required = False

    def clean(self):
        data = super().clean()
        if not self._user or not self._user.is_authenticated:
            return data
        if is_personnel_admin(self._user):
            unit = data.get("unit")
        else:
            # Force UIC uploads to their account unit so a forged POST cannot
            # create office-duty rows for another district.
            unit = getattr(self._user, "unit", None)
            if not unit:
                raise forms.ValidationError("Your account has no unit assigned.")
            data["unit"] = unit
        if unit is not None and not can_create_office_duty(self._user, unit):
            raise forms.ValidationError(
                "You may only assign office duty for your own unit.",
            )
        return data


class OfficeDutyMonthlyUploadForm(OfficeDutyMonthlySelectorForm):
    """Multipart upload of a filled monthly office-duty CSV."""

    csv_file = forms.FileField(
        label="Filled CSV file",
        widget=forms.ClearableFileInput(
            attrs={"class": "form-control", "accept": ".csv,text/csv"},
        ),
    )


class OfficeDutyMonthlyStatusFilterForm(forms.Form):
    """Admin dashboard: pick calendar month for the submission matrix."""

    year = forms.IntegerField(
        min_value=2000,
        max_value=2100,
        widget=forms.NumberInput(attrs={"class": "form-control"}),
    )
    month = forms.TypedChoiceField(
        choices=[(m, m) for m in range(1, 13)],
        coerce=int,
        widget=forms.Select(attrs={"class": "form-select"}),
    )


class OfficeDutyEmailUICForm(forms.Form):
    """Admin: send blank template to Unit In-Charge user(s) for a unit + month."""

    unit = forms.ModelChoiceField(
        queryset=Unit.objects.order_by("name"),
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    year = forms.IntegerField(
        min_value=2000,
        max_value=2100,
        widget=forms.NumberInput(attrs={"class": "form-control"}),
    )
    month = forms.TypedChoiceField(
        choices=[(m, m) for m in range(1, 13)],
        coerce=int,
        widget=forms.Select(attrs={"class": "form-select"}),
    )


class VolunteerDeRosterForm(forms.Form):
    """
    Confirms removal from active roster: a calendar date plus a short reason.

    The view sets Volunteer.is_active=False when this validates; the fields map
    directly to Volunteer.derostered_on and Volunteer.deroster_reason.
    """

    derostered_on = forms.DateField(
        label=_("De-roster date"),
        widget=forms.DateInput(attrs={"type": "date", "class": "form-control"}),
    )
    deroster_reason = forms.CharField(
        label=_("Reason for de-rostering"),
        widget=forms.Textarea(attrs={"class": "form-control", "rows": 3}),
        min_length=3,
        help_text=_("Required — e.g. retirement, transfer, disciplinary, own request."),
    )


# ─────────────────────────────────────────────────────────────────────────────
# VOLUNTEER CREATE / UPDATE
#
# App-based roster CRUD so Unit In-Charge operators can add people without
# Django admin. Admin (and CCDTI statewide UIC) may post to any unit; a
# regular UIC may only create/edit volunteers in their assigned unit.
# De-roster / reinstate stay on the detail page — this form does not expose
# is_active so operators cannot bypass the audit fields.
# ─────────────────────────────────────────────────────────────────────────────


def _add_years(value: date, years: int) -> date:
    """
    Return ``value`` shifted by ``years``, clamping 29 Feb onto 28 Feb.

    Python's ``date.replace(year=...)`` raises ValueError on leap-day + N
    years when the target year is not a leap year. Retirement (date of
    attaining 60) should still be filled automatically from date of birth.
    """
    try:
        return value.replace(year=value.year + years)
    except ValueError:
        return value.replace(year=value.year + years, day=28)


class VolunteerForm(forms.ModelForm):
    """
    Create or edit a Volunteer roster row from the web app.

    ``__init__`` receives ``user`` so the unit dropdown is scoped:
      - Admin / statewide UIC → every Unit
      - Unit In-Charge → only ``user.unit`` (their own district)
      - anyone else → empty queryset (the view already 403s)
    """

    class Meta:
        model = Volunteer
        # Deroster fields and is_active are intentionally omitted: new rows
        # start active (model default), and leaving the roster uses the
        # dedicated de-roster / reinstate POST views.
        fields = (
            "unit",
            "serial_no",
            "block",
            "name",
            "gender",
            "category",
            "blood_group",
            "dob",
            "date_60",
            "avatar",
            "mobile",
            "email",
            "guardian_address",
            "aadhar_no",
            "hrms_id",
            "swasthya_sathi",
            "qualification",
            "computer_knowledge",
            "bank_details",
            "registration_date",
            "basic_training_details",
            "special_training_details",
            "extra_activities",
            "exceptional_performance",
            "documents_ref",
        )
        widgets = {
            "unit": forms.Select(attrs={"class": "form-select"}),
            "serial_no": forms.TextInput(attrs={"class": "form-control"}),
            "block": forms.TextInput(attrs={"class": "form-control"}),
            "name": forms.TextInput(attrs={"class": "form-control"}),
            "gender": forms.Select(attrs={"class": "form-select"}),
            "category": forms.Select(attrs={"class": "form-select"}),
            "blood_group": forms.Select(attrs={"class": "form-select"}),
            "dob": forms.DateInput(attrs={"type": "date", "class": "form-control"}),
            "date_60": forms.DateInput(attrs={"type": "date", "class": "form-control"}),
            "avatar": forms.ClearableFileInput(
                attrs={"class": "form-control", "accept": "image/*"},
            ),
            "mobile": forms.TextInput(attrs={"class": "form-control"}),
            "email": forms.EmailInput(attrs={"class": "form-control"}),
            "guardian_address": forms.Textarea(
                attrs={"class": "form-control", "rows": 3},
            ),
            "hrms_id": forms.TextInput(attrs={"class": "form-control"}),
            "swasthya_sathi": forms.CheckboxInput(
                attrs={"class": "form-check-input"},
            ),
            "qualification": forms.TextInput(attrs={"class": "form-control"}),
            "computer_knowledge": forms.CheckboxInput(
                attrs={"class": "form-check-input"},
            ),
            "bank_details": forms.Textarea(attrs={"class": "form-control", "rows": 2}),
            "registration_date": forms.DateInput(
                attrs={"type": "date", "class": "form-control"},
            ),
            "basic_training_details": forms.Textarea(
                attrs={"class": "form-control", "rows": 2},
            ),
            "special_training_details": forms.Textarea(
                attrs={"class": "form-control", "rows": 2},
            ),
            "extra_activities": forms.Textarea(
                attrs={"class": "form-control", "rows": 2},
            ),
            "exceptional_performance": forms.Textarea(
                attrs={"class": "form-control", "rows": 2},
            ),
            "documents_ref": forms.TextInput(attrs={"class": "form-control"}),
        }

    # Declared on the form (not only as a Meta widget) so max_length is 14
    # instead of the model's 12. Spaced UIDAI input ("4522 1011 5273") is
    # normalised in clean_aadhar_no() before AADHAAR_VALIDATOR runs.
    aadhar_no = forms.CharField(
        required=False,
        max_length=14,
        label=_("Aadhaar Card No."),
        widget=forms.TextInput(
            attrs={
                "class": "form-control",
                "maxlength": "14",
                "inputmode": "numeric",
                "title": AADHAAR_VALIDATOR.message,
            },
        ),
    )

    def __init__(self, *args, user=None, **kwargs):
        # Keep the operator so clean_unit() can reject a forged unit PK.
        self._user = user
        super().__init__(*args, **kwargs)

        # Serial number is unique per unit (DB constraint). Spell that out
        # next to the field so UICs do not reuse another volunteer's register no.
        self.fields["serial_no"].help_text = _(
            "Unique within this unit (unit register serial).",
        )
        self.fields["aadhar_no"].help_text = AADHAAR_VALIDATOR.message
        self.fields["date_60"].help_text = _(
            "Leave blank to fill automatically from date of birth (DOB + 60 years).",
        )
        self.fields["documents_ref"].help_text = _(
            "Optional media path or filename for the volunteer's document PDF.",
        )

        # Unit choices: statewide operators see every district; a UIC sees
        # only the unit attached to their login (not child units — those have
        # their own UIC). Empty queryset if the view somehow reached here
        # without a unit, so POST cannot pick an arbitrary PK.
        if is_volunteer_selection_admin(user):
            self.fields["unit"].queryset = Unit.objects.order_by("name")
        elif (
            user is not None
            and getattr(user, "is_unit_in_charge", False)
            and getattr(user, "unit_id", None) is not None
        ):
            self.fields["unit"].queryset = Unit.objects.filter(pk=user.unit_id)
        else:
            self.fields["unit"].queryset = Unit.objects.none()

    def clean_unit(self):
        """
        Reject a unit outside the operator's allowed set.

        ModelChoiceField already limits choices to the form queryset; this
        re-states the Admin-any / UIC-own-unit rule so a future queryset
        change cannot silently widen POST access.
        """
        unit = self.cleaned_data.get("unit")
        if unit is None:
            return unit
        if is_volunteer_selection_admin(self._user):
            return unit
        if (
            self._user is not None
            and getattr(self._user, "unit_id", None) is not None
            and unit.pk == self._user.unit_id
        ):
            return unit
        raise forms.ValidationError(
            _("You may only add a volunteer to your own unit."),
        )

    def clean_aadhar_no(self):
        """
        Normalise spaced input, then enforce the model's AADHAAR_VALIDATOR.

        The model RegexValidator expects exactly 12 digits (no spaces). The
        form field allows up to 14 characters so operators can type UIDAI-style
        groups; ``normalize_aadhaar`` strips non-digits first, then the shared
        validator rejects wrong digit counts with the same message as admin.
        """
        raw = (self.cleaned_data.get("aadhar_no") or "").strip()
        if not raw:
            return ""
        normalized = normalize_aadhaar(raw)
        if not normalized:
            raise forms.ValidationError(
                AADHAAR_VALIDATOR.message,
                code="invalid",
            )
        AADHAAR_VALIDATOR(normalized)
        return normalized

    def clean(self):
        """
        Fill date_60 from dob when the operator left retirement date blank.

        Cross-field logic belongs in clean() (not clean_date_60) because it
        needs both values after individual field cleaning has run.
        """
        cleaned = super().clean()
        dob = cleaned.get("dob")
        date_60 = cleaned.get("date_60")
        if dob and not date_60:
            cleaned["date_60"] = _add_years(dob, 60)
        return cleaned


# ─────────────────────────────────────────────────────────────────────────────
# SOI CREATE / UPDATE
#
# Web CRUD for Staff-officer Cum Instructor roster rows. Admin may post an SOI
# to any unit; UIC may only choose a unit inside their managed tree.
# ─────────────────────────────────────────────────────────────────────────────


class SoiForm(forms.ModelForm):
    """
    Create or edit an SOI roster record (including optional avatar + User link).

    ``__init__`` receives ``user`` so the unit queryset and linked-user choices
    respect Admin vs UIC scope. Model.clean() still enforces that a linked User
    holds Admin or Unit In-Charge role.
    """

    class Meta:
        model = Soi
        fields = (
            "unit",
            "name",
            "gender",
            "dob",
            "blood_group",
            "address",
            "aadhar_no",
            "hrms_number",
            "avatar",
            "user",
            "is_active",
        )
        widgets = {
            "unit": forms.Select(attrs={"class": "form-select"}),
            "name": forms.TextInput(attrs={"class": "form-control"}),
            "gender": forms.Select(attrs={"class": "form-select"}),
            "dob": forms.DateInput(attrs={"type": "date", "class": "form-control"}),
            "blood_group": forms.Select(attrs={"class": "form-select"}),
            "address": forms.Textarea(attrs={"class": "form-control", "rows": 3}),
            "aadhar_no": forms.TextInput(
                attrs={"class": "form-control", "maxlength": "12"},
            ),
            "hrms_number": forms.TextInput(attrs={"class": "form-control"}),
            "avatar": forms.ClearableFileInput(
                attrs={"class": "form-control", "accept": "image/*"},
            ),
            "user": forms.Select(attrs={"class": "form-select"}),
            "is_active": forms.CheckboxInput(attrs={"class": "form-check-input"}),
        }

    def __init__(self, *args, user=None, **kwargs):
        # Stash the requesting user so clean() can re-check unit scope on POST.
        self._user = user
        super().__init__(*args, **kwargs)

        User = get_user_model()
        # Linked accounts must already be Admin or UIC — Volunteer-role users
        # are never offered in the dropdown.
        user_qs = User.objects.filter(
            role__in=[UserRole.ADMIN, UserRole.UNIT_IN_CHARGE],
        ).order_by("username")
        self.fields["user"].queryset = user_qs
        self.fields["user"].required = False
        self.fields["user"].empty_label = _("— No linked login —")

        # Unit choices: Admin → every unit; UIC → managed tree only.
        if is_volunteer_selection_admin(user):
            self.fields["unit"].queryset = Unit.objects.order_by("name")
        elif (
            user is not None
            and getattr(user, "is_unit_in_charge", False)
            and getattr(user, "unit", None) is not None
        ):
            self.fields["unit"].queryset = user.unit.managed_units()
        else:
            self.fields["unit"].queryset = Unit.objects.none()

    def clean_unit(self):
        """
        Reject a forged unit PK outside the operator's managed tree.

        ModelChoiceField already ensures the PK exists in the form queryset,
        but we re-check here so Admin/UIC rules stay explicit in one place.
        """
        unit = self.cleaned_data.get("unit")
        if unit is None:
            return unit
        if is_volunteer_selection_admin(self._user):
            return unit
        if (
            self._user is not None
            and getattr(self._user, "unit", None) is not None
            and unit.pk in self._user.unit.managed_unit_ids()
        ):
            return unit
        raise forms.ValidationError(
            _("You may only post an SOI to your unit or a supervised unit."),
        )

