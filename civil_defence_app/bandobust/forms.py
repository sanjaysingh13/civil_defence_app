"""
Bandobust forms — create/edit detailment with volunteers and equipment.

Volunteer selection uses a ModelMultipleChoiceField backed by autocomplete
chips in the template (same pattern as Training).

Resource pools (``statewide_resources`` / Admin):
  - Volunteers, equipment: every active / functional item statewide.
UIC: owning unit + descendants (``managed_unit_ids``).
"""

from django import forms
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

from civil_defence_app.equipment.models import Equipment
from civil_defence_app.personnel.models import Unit
from civil_defence_app.personnel.models import Volunteer
from civil_defence_app.personnel.resource_scope import functional_equipment_queryset
from civil_defence_app.personnel.volunteer_scope import volunteer_name_order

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
        help_text=_(
            "Type to search. Admins may pick any unit statewide; "
            "Unit In-Charge sees their unit and subunits."
        ),
        widget=forms.SelectMultiple(
            attrs={
                "class": "d-none",
                "id": "id_equipment_items",
                "aria-hidden": "true",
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
        statewide_resources=False,
        statewide_volunteers=None,
        is_edit=False,
        exclude_volunteer_ids=None,
        exclude_equipment_ids=None,
        **kwargs,
    ):
        """
        Scope volunteers and equipment by Admin/UIC rule.

        ``statewide_resources`` (Admin) opens both pools statewide. UIC uses
        the owning unit's managed tree. ``is_edit`` relaxes the “at least one
        volunteer” rule. Exclude IDs skip people / gear already on the duty.
        """
        super().__init__(*args, **kwargs)
        self._is_edit = is_edit
        self._unit = unit
        # Prefer statewide_resources; accept legacy statewide_volunteers alias.
        if statewide_volunteers is not None:
            statewide_resources = statewide_volunteers
        self._statewide_resources = statewide_resources
        self._managed_unit_ids = unit.managed_unit_ids() if unit is not None else []

        if allow_unit_selection:
            if unit is not None:
                self.initial["unit"] = unit
        else:
            self.fields.pop("unit", None)

        # Volunteer queryset: Admin = all active; UIC = managed tree.
        # ModelMultipleChoiceField re-validates posted PKs against this queryset.
        if self._statewide_resources:
            vol_qs = (
                Volunteer.objects.filter(is_active=True)
                .select_related("unit")
                .order_by(*volunteer_name_order())
            )
        elif unit is not None:
            vol_qs = (
                Volunteer.objects.filter(
                    unit_id__in=self._managed_unit_ids,
                    is_active=True,
                )
                .select_related("unit")
                .order_by(*volunteer_name_order())
            )
        else:
            vol_qs = Volunteer.objects.none()

        if exclude_volunteer_ids:
            vol_qs = vol_qs.exclude(pk__in=exclude_volunteer_ids)
        self.fields["volunteers"].queryset = vol_qs

        # Equipment: same Admin statewide / UIC managed-tree rule.
        eq_qs = functional_equipment_queryset(
            statewide=self._statewide_resources,
            unit=unit,
        )
        if exclude_equipment_ids:
            eq_qs = eq_qs.exclude(pk__in=exclude_equipment_ids)
        self.fields["equipment_items"].queryset = eq_qs

        if is_edit:
            self.fields["volunteers"].label = _("Additional volunteers (optional)")
            self.fields["equipment_items"].label = _(
                "Additional equipment (optional)",
            )

    def selected_resource_chips(self, field_name: str) -> list[dict[str, str]]:
        """
        Bound-form chip seed for hidden multi-selects (volunteers / equipment).

        Loads only posted PKs so failed validation does not re-serialize the
        statewide pool into HTML.
        """
        if not self.is_bound:
            return []
        data = self.data
        if hasattr(data, "getlist"):
            raw = list(data.getlist(field_name))
        else:
            raw_val = data.get(field_name, [])
            if raw_val is None:
                raw = []
            elif isinstance(raw_val, (list, tuple)):
                raw = list(raw_val)
            else:
                raw = [raw_val]
        parsed: list[int] = []
        for pk_str in raw:
            try:
                parsed.append(int(pk_str))
            except (TypeError, ValueError):
                continue
        if not parsed:
            return []
        field = self.fields.get(field_name)
        if field is None:
            return []
        return [
            {"value": str(obj.pk), "label": str(obj)}
            for obj in field.queryset.filter(pk__in=parsed)
        ]

    @property
    def selected_volunteer_chips(self) -> list[dict[str, str]]:
        """Template-safe chip seed for volunteers (json_script)."""
        return self.selected_resource_chips("volunteers")

    @property
    def selected_equipment_chips(self) -> list[dict[str, str]]:
        """Template-safe chip seed for equipment (json_script)."""
        return self.selected_resource_chips("equipment_items")

    def clean(self):
        """
        Validate date order and require ≥1 volunteer on create.

        Model.clean also checks dates; we surface the same rule here so the
        form shows field errors before save. Volunteer / equipment PKs are
        already limited by ModelMultipleChoiceField querysets (Admin/UIC scope).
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
