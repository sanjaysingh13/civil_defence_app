"""
Bandobust forms — create/edit detailment with volunteers and equipment.

Volunteer selection uses a ModelMultipleChoiceField backed by autocomplete
chips in the template (same pattern as Training). Equipment is optional and
scoped to the owning unit plus descendants.

Volunteer pool:
  - Admin (``statewide_volunteers=True``): every active volunteer statewide.
  - UIC: owning unit + descendants (``managed_unit_ids``).
"""

from django import forms
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

from civil_defence_app.equipment.models import Equipment
from civil_defence_app.personnel.models import Unit
from civil_defence_app.personnel.models import Volunteer

from .models import BandobustDuty


class BandobustDutyForm(forms.ModelForm):
    """
    Create or edit a BandobustDuty plus volunteer/equipment selections.

    On create, at least one volunteer is required. On edit (Admin unlock),
    additional volunteers are optional — already-assigned people stay unless
    removed via a separate action later; this form appends new ones.
    """

    unit = forms.ModelChoiceField(
        queryset=Unit.objects.order_by("name"),
        required=False,
        label=_("Owning Unit"),
        widget=forms.Select(attrs={"class": "form-select"}),
    )

    volunteers = forms.ModelMultipleChoiceField(
        queryset=Volunteer.objects.none(),
        required=False,
        label=_("Volunteers"),
        help_text=_("Type to search by name, then add each person."),
        widget=forms.SelectMultiple(
            attrs={
                # Hidden multi-select: chips / autocomplete sync selected options.
                "class": "d-none",
                "id": "id_volunteers",
                "aria-hidden": "true",
            },
        ),
    )

    equipment_items = forms.ModelMultipleChoiceField(
        queryset=Equipment.objects.none(),
        required=False,
        label=_("Equipment (optional)"),
        help_text=_("Select functional equipment from units you manage."),
        widget=forms.SelectMultiple(
            attrs={
                "class": "form-select",
                "size": "6",
                "id": "id_equipment_items",
            },
        ),
    )

    class Meta:
        model = BandobustDuty
        fields = [
            "title",
            "location_text",
            "start_date",
            "end_date",
        ]
        widgets = {
            "title": forms.TextInput(
                attrs={
                    "class": "form-control",
                    "placeholder": "e.g. Gangasagar temple duty at Sagar island",
                    "autofocus": True,
                },
            ),
            "location_text": forms.TextInput(
                attrs={
                    "class": "form-control",
                    "placeholder": "Sagar Island, South 24 Parganas",
                },
            ),
            "start_date": forms.DateInput(
                attrs={"class": "form-control", "type": "date"},
            ),
            "end_date": forms.DateInput(
                attrs={"class": "form-control", "type": "date"},
            ),
        }

    def __init__(
        self,
        *args,
        unit=None,
        allow_unit_selection=False,
        statewide_volunteers=False,
        is_edit=False,
        exclude_volunteer_ids=None,
        exclude_equipment_ids=None,
        **kwargs,
    ):
        """
        Scope equipment to ``unit`` (+ descendants); volunteers by Admin/UIC rule.

        ``statewide_volunteers`` (Admin) opens the volunteer pool statewide while
        equipment stays on the owning unit tree. ``is_edit`` relaxes the
        “at least one volunteer” rule. Exclude IDs skip people / gear already
        allocated on edit.
        """
        super().__init__(*args, **kwargs)
        self._is_edit = is_edit
        self._unit = unit
        self._statewide_volunteers = statewide_volunteers
        self._managed_unit_ids = unit.managed_unit_ids() if unit is not None else []

        if allow_unit_selection:
            if unit is not None:
                self.initial["unit"] = unit
        else:
            self.fields.pop("unit", None)

        # Volunteer queryset: Admin = all active; UIC = managed tree.
        # ModelMultipleChoiceField re-validates posted PKs against this queryset.
        if self._statewide_volunteers:
            vol_qs = (
                Volunteer.objects.filter(is_active=True)
                .select_related("unit")
                .order_by("unit__name", "name")
            )
        elif unit is not None:
            vol_qs = (
                Volunteer.objects.filter(
                    unit_id__in=self._managed_unit_ids,
                    is_active=True,
                )
                .select_related("unit")
                .order_by("unit__name", "name")
            )
        else:
            vol_qs = Volunteer.objects.none()

        if exclude_volunteer_ids:
            vol_qs = vol_qs.exclude(pk__in=exclude_volunteer_ids)
        self.fields["volunteers"].queryset = vol_qs

        if unit is not None:
            eq_qs = Equipment.objects.filter(
                unit_id__in=self._managed_unit_ids,
                status="OK",
            ).order_by("unit__name", "category", "name")
            if exclude_equipment_ids:
                eq_qs = eq_qs.exclude(pk__in=exclude_equipment_ids)
            self.fields["equipment_items"].queryset = eq_qs

        if is_edit:
            self.fields["volunteers"].label = _("Additional volunteers (optional)")
            self.fields["equipment_items"].label = _(
                "Additional equipment (optional)",
            )

    def clean(self):
        """
        Validate date order and require ≥1 volunteer on create.

        Model.clean also checks dates; we surface the same rule here so the
        form shows field errors before save. Volunteer PKs are already limited
        by the ModelMultipleChoiceField queryset (Admin/UIC scope).
        """
        cleaned = super().clean()
        start = cleaned.get("start_date")
        end = cleaned.get("end_date")
        if start and end and end < start:
            raise ValidationError(
                {"end_date": _("End date cannot be before start date.")},
            )

        volunteers = cleaned.get("volunteers")
        if not self._is_edit and not volunteers:
            raise ValidationError(
                {"volunteers": _("Select at least one volunteer.")},
            )
        return cleaned
