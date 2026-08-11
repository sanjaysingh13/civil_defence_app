"""
Forms for creating training programmes and training instances (batches) from the web UI.

Admin users can pick any organising unit and any active volunteer statewide.
Unit In-Charge users are locked to their own organising unit; volunteer
selection expands to that unit plus descendants (managed_unit_ids).

Programme forms also collect Objective / Eligibility / Duration and a dynamic
syllabus table (TrainingSyllabusItem rows) via an inline formset.
"""

from __future__ import annotations

from django import forms
from django.db.models import Q
from django.forms import inlineformset_factory
from django.utils.translation import gettext_lazy as _

from civil_defence_app.personnel.models import Soi
from civil_defence_app.personnel.models import Unit
from civil_defence_app.personnel.models import Volunteer
from civil_defence_app.personnel.soi_scope import soi_autocomplete_label
from civil_defence_app.personnel.soi_scope import soi_scope_shows_unit
from civil_defence_app.personnel.volunteer_scope import is_volunteer_selection_admin
from civil_defence_app.personnel.volunteer_scope import volunteer_autocomplete_label
from civil_defence_app.personnel.volunteer_scope import volunteer_name_order
from civil_defence_app.personnel.volunteer_scope import volunteer_scope_shows_unit

from .models import Training
from .models import TrainingInstance
from .models import TrainingSyllabusItem


# Bootstrap CSS classes reused on every programme / syllabus widget so the
# website forms match the rest of the Civil Defence UI without per-field CSS.
_CONTROL = {"class": "form-control"}
_SELECT = {"class": "form-select"}
_TEXTAREA = {"class": "form-control", "rows": 4}


class MultipleFileInput(forms.FileInput):
    """
    FileInput subclass that allows selecting multiple files at once.

    Django's default FileInput rejects the HTML multiple attribute unless
    allow_multiple_selected is True on the widget class (same pattern as
    IncidentMediaUploadForm in the incidents app).
    """

    allow_multiple_selected = True


class MultipleFileField(forms.FileField):
    """
    FileField that accepts the list returned by MultipleFileInput.

    Standard FileField.clean() expects a single UploadedFile; with
    allow_multiple_selected the widget yields a list, which would otherwise
    fail validation with "No file was submitted".
    """

    def clean(self, data, initial=None):
        # Single-file uploads still arrive as one UploadedFile object.
        single_file_clean = super().clean
        if isinstance(data, (list, tuple)):
            # Validate each selected file; empty multi-select becomes [].
            if not data and self.required:
                return single_file_clean(None, initial)
            result = [single_file_clean(item, initial) for item in data]
            return [f for f in result if f is not None]
        return single_file_clean(data, initial)


class TrainingProgrammeForm(forms.ModelForm):
    """
    Create or update a Training programme definition (Admin-only in the UI).

    Fields cover the catalogue identity (name, type, description) plus the
    detail page content: objective, eligibility, duration. Syllabus rows are
    handled separately by TrainingSyllabusItemFormSet (see below).
    """

    class Meta:
        model = Training
        fields = (
            "name",
            "training_type",
            "description",
            "objective",
            "eligibility",
            "duration",
        )
        widgets = {
            "name": forms.TextInput(attrs=_CONTROL),
            "training_type": forms.Select(attrs=_SELECT),
            "description": forms.Textarea(attrs=_TEXTAREA),
            "objective": forms.Textarea(attrs=_TEXTAREA),
            "eligibility": forms.Textarea(attrs={**_CONTROL, "rows": 3}),
            "duration": forms.TextInput(
                attrs={
                    **_CONTROL,
                    "maxlength": "250",
                    "placeholder": "e.g. 5 days / 40 periods",
                },
            ),
        }


class TrainingSyllabusItemForm(forms.ModelForm):
    """
    One editable row of the syllabus table.

    Blank rows are allowed in the formset so admins can leave unused extra
    slots empty; empty rows are dropped on save (see formset clean / save helpers
    in the views).
    """

    class Meta:
        model = TrainingSyllabusItem
        fields = ("sl_no", "subject", "period_type", "number_of_periods", "sort_order")
        widgets = {
            # Compact inputs so several columns fit in one table row.
            "sl_no": forms.TextInput(
                attrs={**_CONTROL, "maxlength": "3", "style": "min-width: 3.5rem;"},
            ),
            "subject": forms.TextInput(attrs=_CONTROL),
            "period_type": forms.TextInput(
                attrs={**_CONTROL, "maxlength": "10", "style": "min-width: 6rem;"},
            ),
            "number_of_periods": forms.TextInput(
                attrs={**_CONTROL, "maxlength": "3", "style": "min-width: 3.5rem;"},
            ),
            # Hidden: views set sort_order from the formset row index on save.
            "sort_order": forms.HiddenInput(),
        }


# inlineformset_factory builds a FormSet class that:
#   • binds each TrainingSyllabusItem to its parent Training via FK
#   • includes Django's management form (TOTAL_FORMS / INITIAL_FORMS / …)
#   • supports can_delete so admins can remove rows with a checkbox
# extra=3 shows three blank rows on a new programme; edit views still get
# empty slots for adding more without JavaScript (JS can add further rows).
TrainingSyllabusItemFormSet = inlineformset_factory(
    Training,
    TrainingSyllabusItem,
    form=TrainingSyllabusItemForm,
    extra=3,
    can_delete=True,
    # Minimum 0 so a programme may be saved with no syllabus yet.
    min_num=0,
    validate_min=False,
)


def syllabus_row_is_blank(cleaned_data: dict | None) -> bool:
    """
    Return True when a syllabus form row has no meaningful content.

    Used to ignore unused "extra" formset rows and to skip DELETE of empties.
    A row counts as blank only when all visible fields are empty/whitespace.
    """
    if not cleaned_data:
        return True
    # DELETE is a formset flag — ignore it when deciding blankness.
    fields = ("sl_no", "subject", "period_type", "number_of_periods")
    return not any(str(cleaned_data.get(f) or "").strip() for f in fields)


class TrainingInstanceWithVolunteersForm(forms.Form):
    """
    Create one TrainingInstance plus TrainingAttendance rows for selected volunteers.

    The volunteers field is validated against a queryset set in __init__ (all active
    volunteers for Admin; this unit only for UIC). The template pairs it with
    autocomplete UI; submitted values are standard POST multi-values for volunteer PKs.
    """

    training = forms.ModelChoiceField(
        label=_("Training programme"),
        queryset=Training.objects.all(),
        widget=forms.Select(attrs={"class": "form-select", "id": "id_training"}),
    )

    unit = forms.ModelChoiceField(
        label=_("Organising unit"),
        queryset=Unit.objects.all(),
        required=False,
        empty_label=_("Inter-district / not specified"),
        widget=forms.Select(attrs={"class": "form-select", "id": "id_unit"}),
    )

    batch_no = forms.CharField(
        label=_("Batch / certificate prefix"),
        required=False,
        widget=forms.TextInput(attrs={"class": "form-control"}),
    )

    location = forms.CharField(
        label=_("Venue / location"),
        required=False,
        widget=forms.TextInput(attrs={"class": "form-control"}),
    )

    start_date = forms.DateField(
        label=_("Start date"),
        required=False,
        widget=forms.DateInput(attrs={"class": "form-control", "type": "date"}),
    )

    end_date = forms.DateField(
        label=_("End date"),
        required=False,
        widget=forms.DateInput(attrs={"class": "form-control", "type": "date"}),
    )

    instructor = forms.CharField(
        label=_("Instructor"),
        required=False,
        widget=forms.TextInput(attrs={"class": "form-control"}),
    )

    notes = forms.CharField(
        label=_("Notes"),
        required=False,
        widget=forms.Textarea(attrs={"class": "form-control", "rows": 3}),
    )

    volunteers = forms.ModelMultipleChoiceField(
        label=_("Volunteers to enrol"),
        queryset=Volunteer.objects.none(),
        required=True,
        help_text=_("Type to search, then add each person. At least one volunteer is required."),
        widget=forms.SelectMultiple(
            attrs={
                "class": "form-select",
                "id": "id_volunteers",
                "aria-describedby": "volunteers-field-help",
            }
        ),
    )

    # Optional SOI enrolment — same Admin/UIC scope as volunteers.
    sois = forms.ModelMultipleChoiceField(
        label=_("SOIs to enrol"),
        queryset=Soi.objects.none(),
        required=False,
        help_text=_("Optional. Type to search SOIs who will also attend this batch."),
        widget=forms.SelectMultiple(
            attrs={
                "class": "form-select",
                "id": "id_sois",
                "aria-describedby": "sois-field-help",
            }
        ),
    )

    def __init__(self, *args, user=None, **kwargs):
        # Store the requesting user so save_instance() can decide Admin vs UIC
        # scoping (Admin may pick any unit; UIC is locked to their own unit).
        # Volunteer queryset uses the shared helper: Admin = statewide,
        # UIC = managed unit tree (own unit + descendants).
        from civil_defence_app.personnel.soi_scope import active_sois_queryset
        from civil_defence_app.personnel.volunteer_scope import (
            active_volunteers_queryset,
        )

        super().__init__(*args, **kwargs)
        self._user = user
        is_admin = is_volunteer_selection_admin(user)
        if is_admin:
            # Statewide pool — ModelMultipleChoiceField still validates posted PKs.
            self.fields["volunteers"].queryset = active_volunteers_queryset(user)
            self.fields["sois"].queryset = active_sois_queryset(user)
        else:
            # UIC: hide the organising-unit field and limit people to the
            # managed tree rooted at their account unit.
            self.fields.pop("unit")
            self.fields["volunteers"].queryset = active_volunteers_queryset(
                user,
                unit=getattr(user, "unit", None),
            )
            self.fields["sois"].queryset = active_sois_queryset(
                user,
                unit=getattr(user, "unit", None),
            )

    def clean(self):
        # Cross-field rule: if both dates are present, end cannot precede start.
        cleaned = super().clean()
        start = cleaned.get("start_date")
        end = cleaned.get("end_date")
        if start and end and end < start:
            raise forms.ValidationError(
                _("End date cannot be before start date."),
            )
        return cleaned

    def save_instance(self):
        """
        Persist TrainingInstance. Caller must wrap in transaction.atomic and
        create TrainingAttendance rows for cleaned_data['volunteers'].
        """
        data = self.cleaned_data
        # Admin picks organising unit on the form; UIC is always their own unit.
        if is_volunteer_selection_admin(self._user):
            unit = data.get("unit")
        else:
            unit = self._user.unit

        return TrainingInstance.objects.create(
            training=data["training"],
            unit=unit,
            batch_no=data.get("batch_no") or "",
            location=data.get("location") or "",
            start_date=data.get("start_date"),
            end_date=data.get("end_date"),
            instructor=data.get("instructor") or "",
            notes=data.get("notes") or "",
        )


class TrainingInstanceEditForm(forms.ModelForm):
    """
    Edit an existing TrainingInstance: metadata (dates, venue, …) plus
    volunteer / SOI enrolment, using the same autocomplete chip UI as create.

    Attendance rows are not ModelForm fields — the view calls
    ``sync_attendance()`` after ``save()`` to add/remove through-table rows
    while preserving ``enrolled_by`` on people who stay enrolled.
    """

    # Extra non-model fields: same widgets / help text as the create form so
    # the edit template can reuse the same jQuery UI autocomplete + chips JS.
    volunteers = forms.ModelMultipleChoiceField(
        label=_("Volunteers enrolled"),
        queryset=Volunteer.objects.none(),
        required=True,
        help_text=_(
            "Type to search, then add or remove people. At least one volunteer is required."
        ),
        widget=forms.SelectMultiple(
            attrs={
                "class": "form-select",
                "id": "id_volunteers",
                "aria-describedby": "volunteers-field-help",
            }
        ),
    )

    sois = forms.ModelMultipleChoiceField(
        label=_("SOIs enrolled"),
        queryset=Soi.objects.none(),
        required=False,
        help_text=_("Optional. Type to search SOIs who will also attend this batch."),
        widget=forms.SelectMultiple(
            attrs={
                "class": "form-select",
                "id": "id_sois",
                "aria-describedby": "sois-field-help",
            }
        ),
    )

    class Meta:
        model = TrainingInstance
        fields = (
            "training",
            "unit",
            "batch_no",
            "location",
            "start_date",
            "end_date",
            "instructor",
            "notes",
        )
        widgets = {
            "training": forms.Select(attrs=_SELECT),
            "unit": forms.Select(attrs=_SELECT),
            "batch_no": forms.TextInput(attrs=_CONTROL),
            "location": forms.TextInput(attrs=_CONTROL),
            "start_date": forms.DateInput(
                attrs={**_CONTROL, "type": "date"},
                format="%Y-%m-%d",
            ),
            "end_date": forms.DateInput(
                attrs={**_CONTROL, "type": "date"},
                format="%Y-%m-%d",
            ),
            "instructor": forms.TextInput(attrs=_CONTROL),
            "notes": forms.Textarea(attrs={**_CONTROL, "rows": 3}),
        }

    def __init__(self, *args, user=None, **kwargs):
        """
        Admin may change organising unit; UIC keeps their unit and cannot
        reassign the batch to another district.

        Volunteer / SOI querysets follow create-form scope (Admin statewide,
        UIC managed tree). Already-enrolled people are always included in the
        queryset so saving an edit cannot silently drop out-of-scope trainees
        who were enrolled earlier (e.g. by Admin).
        """
        # Import scope helpers lazily (same pattern as the create form) so
        # forms.py stays light at import time and tests can patch helpers.
        from civil_defence_app.personnel.soi_scope import active_sois_queryset
        from civil_defence_app.personnel.volunteer_scope import (
            active_volunteers_queryset,
        )

        super().__init__(*args, **kwargs)
        self._user = user
        # Accept HTML date inputs on both GET (initial) and POST.
        self.fields["start_date"].input_formats = ["%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"]
        self.fields["end_date"].input_formats = ["%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"]
        self.fields["unit"].required = False
        self.fields["unit"].empty_label = _("Inter-district / not specified")

        if not is_volunteer_selection_admin(user):
            # UIC: lock unit to the instance's current unit (usually their own).
            self.fields.pop("unit", None)

        # ── Scope the people pickers (Admin = statewide, UIC = managed tree) ─
        # ``unit`` for UIC is their account unit (form organising unit is locked).
        scope_unit = None
        if not is_volunteer_selection_admin(user):
            scope_unit = getattr(user, "unit", None)

        volunteer_qs = active_volunteers_queryset(user, unit=scope_unit)
        soi_qs = active_sois_queryset(user, unit=scope_unit)

        # PKs already on this batch — union into the queryset so ModelMultipleChoiceField
        # still accepts them on POST even if they sit outside the UIC tree.
        enrolled_volunteer_ids: list[int] = []
        enrolled_soi_ids: list[int] = []
        if self.instance and self.instance.pk:
            enrolled_volunteer_ids = list(
                self.instance.attendances.values_list("volunteer_id", flat=True),
            )
            enrolled_soi_ids = list(
                self.instance.soi_attendances.values_list("soi_id", flat=True),
            )
            # Q(pk__in=…) | Q(pk__in=enrolled) keeps scoped + already enrolled.
            if enrolled_volunteer_ids:
                volunteer_qs = Volunteer.objects.filter(
                    Q(pk__in=volunteer_qs.values("pk"))
                    | Q(pk__in=enrolled_volunteer_ids),
                ).select_related("unit").order_by(*volunteer_name_order())
            if enrolled_soi_ids:
                soi_qs = Soi.objects.filter(
                    Q(pk__in=soi_qs.values("pk")) | Q(pk__in=enrolled_soi_ids),
                ).select_related("unit").order_by("unit__name", "name")

            # Prefill chips on GET with whoever is currently enrolled.
            self.fields["volunteers"].initial = enrolled_volunteer_ids
            self.fields["sois"].initial = enrolled_soi_ids

        self.fields["volunteers"].queryset = volunteer_qs
        self.fields["sois"].queryset = soi_qs

    def clean(self):
        cleaned = super().clean()
        start = cleaned.get("start_date")
        end = cleaned.get("end_date")
        if start and end and end < start:
            raise forms.ValidationError(
                _("End date cannot be before start date."),
            )
        return cleaned

    def selected_volunteer_options(self) -> list[tuple[int, str]]:
        """
        ``(pk, label)`` pairs for the hidden multi-select / chips on the edit page.

        On GET we use ``initial`` (current attendance). On a bound POST (including
        validation errors) we use the submitted PKs so chips survive a failed save.
        Labels match autocomplete (unit suffix for Admin / multi-unit UIC).
        """
        field = self.fields["volunteers"]
        if self.is_bound:
            # getlist keeps every posted volunteer PK even before full clean().
            raw_ids = self.data.getlist("volunteers")
            qs = field.queryset.filter(pk__in=raw_ids)
        else:
            initial = self.fields["volunteers"].initial or []
            qs = field.queryset.filter(pk__in=initial)

        show_unit = volunteer_scope_shows_unit(
            self._user,
            unit=getattr(self._user, "unit", None),
        )
        return [
            (vol.pk, volunteer_autocomplete_label(vol, show_unit=show_unit))
            for vol in qs
        ]

    def selected_soi_options(self) -> list[tuple[int, str]]:
        """Same as ``selected_volunteer_options`` but for optional SOI chips."""
        field = self.fields["sois"]
        if self.is_bound:
            raw_ids = self.data.getlist("sois")
            qs = field.queryset.filter(pk__in=raw_ids)
        else:
            initial = self.fields["sois"].initial or []
            qs = field.queryset.filter(pk__in=initial)

        show_unit = soi_scope_shows_unit(
            self._user,
            unit=getattr(self._user, "unit", None),
        )
        return [
            (soi.pk, soi_autocomplete_label(soi, show_unit=show_unit))
            for soi in qs
        ]

    def sync_attendance(self, *, enrolled_by) -> tuple[int, int, int, int]:
        """
        Align TrainingAttendance / TrainingSoiAttendance with cleaned_data.

        - New people get a fresh through-row with ``enrolled_by`` set.
        - Removed people have their through-row deleted.
        - People who stay enrolled keep their existing row (and enrolled_by).

        Returns ``(vols_added, vols_removed, sois_added, sois_removed)`` for
        the success message. Caller must wrap in ``transaction.atomic``.
        """
        from .models import TrainingAttendance
        from .models import TrainingSoiAttendance

        instance = self.instance
        desired_vol_ids = {v.pk for v in self.cleaned_data["volunteers"]}
        current_vol_ids = set(
            instance.attendances.values_list("volunteer_id", flat=True),
        )
        vols_to_add = desired_vol_ids - current_vol_ids
        vols_to_remove = current_vol_ids - desired_vol_ids

        if vols_to_remove:
            TrainingAttendance.objects.filter(
                training_instance=instance,
                volunteer_id__in=vols_to_remove,
            ).delete()
        if vols_to_add:
            TrainingAttendance.objects.bulk_create(
                [
                    TrainingAttendance(
                        volunteer_id=pk,
                        training_instance=instance,
                        enrolled_by=enrolled_by,
                    )
                    for pk in vols_to_add
                ],
            )

        desired_soi_ids = {s.pk for s in (self.cleaned_data.get("sois") or [])}
        current_soi_ids = set(
            instance.soi_attendances.values_list("soi_id", flat=True),
        )
        sois_to_add = desired_soi_ids - current_soi_ids
        sois_to_remove = current_soi_ids - desired_soi_ids

        if sois_to_remove:
            TrainingSoiAttendance.objects.filter(
                training_instance=instance,
                soi_id__in=sois_to_remove,
            ).delete()
        if sois_to_add:
            TrainingSoiAttendance.objects.bulk_create(
                [
                    TrainingSoiAttendance(
                        soi_id=pk,
                        training_instance=instance,
                        enrolled_by=enrolled_by,
                    )
                    for pk in sois_to_add
                ],
            )

        return (
            len(vols_to_add),
            len(vols_to_remove),
            len(sois_to_add),
            len(sois_to_remove),
        )


class TrainingInstancePhotoUploadForm(forms.Form):
    """
    Upload one or more photographs for an existing TrainingInstance (batch).

    Uses a plain Form (not ModelForm) because Django ModelForms handle only a
    single FileField cleanly. Multiple files are collected in the view via
    request.FILES.getlist("images"). The 'images' field is required so the
    manage page cannot submit an empty upload by accident.
    """

    images = MultipleFileField(
        label=_("Photographs"),
        required=True,
        # MultipleFileField cleans the list from MultipleFileInput; the view
        # still uses getlist("images") so multi-upload works even if cleaned_data
        # shape differs between single- and multi-file POSTs.
        widget=MultipleFileInput(
            attrs={
                "class": "form-control",
                "multiple": True,
                "accept": "image/jpeg,image/png,image/gif,image/webp",
            },
        ),
    )

    caption = forms.CharField(
        max_length=255,
        required=False,
        label=_("Caption (applied to all uploaded photos)"),
        widget=forms.TextInput(
            attrs={
                **_CONTROL,
                "placeholder": "e.g. Closing ceremony / Practical drill…",
            },
        ),
    )
