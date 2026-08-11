"""
Personnel app forms.

Small forms used by views that need validation beyond raw POST parsing.
"""

from django import forms
from django.contrib.auth import get_user_model
from django.utils.translation import gettext_lazy as _

from civil_defence_app.personnel.models import Soi
from civil_defence_app.personnel.models import Unit
from civil_defence_app.personnel.permissions import can_create_office_duty
from civil_defence_app.personnel.permissions import is_personnel_admin
from civil_defence_app.personnel.volunteer_scope import is_volunteer_selection_admin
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


# ─────────────────────────────────────────────────────────────────────────────
# UNIT HIERARCHY (ADMIN)
#
# Staff use this form on a dedicated Unit admin page to link / unlink parent
# and child units without editing each Unit change form by hand.
# Two listboxes (HTML <select size="…">) show every unit; the operator picks
# one parent and one child, then clicks Set parent or Remove parent.
# ─────────────────────────────────────────────────────────────────────────────


class UnitHierarchyForm(forms.Form):
    """
    Pick one parent unit and one child unit for hierarchy set/remove.

    The admin view reads the clicked button (``action=set`` or ``action=remove``)
    from POST separately; this form only validates the two unit selections.
    Cycle detection runs later via ``Unit.full_clean()`` after assigning parent.
    """

    # size=16 turns the <select> into a scrollable listbox instead of a
    # one-line dropdown — easier when scanning many district names.
    parent = forms.ModelChoiceField(
        queryset=Unit.objects.order_by("name"),
        label=_("Parent unit"),
        empty_label=None,
        widget=forms.Select(attrs={"size": "16", "style": "width:100%; min-width:18rem;"}),
        help_text=_("The HQ or supervising unit (e.g. Kolkata, HQ)."),
    )
    child = forms.ModelChoiceField(
        queryset=Unit.objects.order_by("name"),
        label=_("Child unit"),
        empty_label=None,
        widget=forms.Select(attrs={"size": "16", "style": "width:100%; min-width:18rem;"}),
        help_text=_("The subunit that will report to the parent (e.g. KOLKATA (CSA))."),
    )

    def clean(self):
        """
        Reject the same unit in both boxes before the view touches the DB.

        Cycle detection (parent is already a descendant of child) lives on
        ``Unit.clean()`` and runs when the view calls ``child.full_clean()``.
        """
        cleaned = super().clean()
        parent = cleaned.get("parent")
        child = cleaned.get("child")
        if parent is not None and child is not None and parent.pk == child.pk:
            raise forms.ValidationError(
                _("Parent and child must be two different units."),
            )
        return cleaned

