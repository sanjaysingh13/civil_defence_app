"""
Training app views.

TrainingListView               — catalogue of Training programmes (scoped for UIC).
TrainingProgrammeCreateView    — Admin: new programme from the website.
TrainingProgrammeUpdateView    — Admin: edit programme details + syllabus on the website.
TrainingDetailView             — one programme (objective, eligibility, duration, syllabus).
TrainingInstanceListView       — batches (scoped for UIC to own unit).
TrainingInstanceCreateView     — Admin or UIC: new batch + attendance from the website.
TrainingInstanceUpdateView     — Admin / own-unit UIC: edit batch dates, metadata & enrolment.
TrainingInstanceDetailView     — one batch (attendance + photograph carousel).
TrainingInstancePhotoManageView — Admin / own-unit UIC: upload & delete batch photographs.
VolunteerSearchView            — JSON for volunteer autocomplete (Admin or UIC).
TrainingCoverageSummaryView    — all units: volunteer + attendance coverage totals.
TrainingUnitSummaryView        — one unit: attendance counts per programme.
"""

from __future__ import annotations

from pathlib import Path

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.mixins import UserPassesTestMixin
from django.db import transaction
from django.db.models import Count
from django.db.models import Prefetch
from django.db.models import Q
from django.db.models.functions import Lower
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.shortcuts import redirect
from django.shortcuts import render
from django.urls import reverse_lazy
from django.views import View
from django.views.generic import DetailView
from django.views.generic import FormView
from django.views.generic import ListView
from django.views.generic import TemplateView
from django.views.generic.edit import CreateView
from django.views.generic.edit import UpdateView

from civil_defence_app.personnel.volunteer_scope import (
    can_search_volunteers_for_selection,
)
from civil_defence_app.personnel.volunteer_scope import assignment_volunteer_name_order
from civil_defence_app.personnel.volunteer_scope import is_volunteer_selection_admin
from civil_defence_app.personnel.volunteer_scope import search_active_volunteers

from .forms import TrainingInstanceEditForm
from .forms import TrainingInstancePhotoUploadForm
from .forms import TrainingInstanceWithVolunteersForm
from .forms import TrainingProgrammeForm
from .forms import TrainingSyllabusItemFormSet
from .forms import syllabus_row_is_blank
from .models import Training
from .models import TrainingAttendance
from .models import TrainingSoiAttendance
from .models import TrainingInstance
from .models import TrainingInstancePhoto
from .models import TrainingType


def _is_admin(user) -> bool:
    # Same rule as statewide volunteer selection (Admin role or Django superuser).
    return is_volunteer_selection_admin(user)


def _can_manage_training_instances(user) -> bool:
    """Admin/superuser or Unit In-Charge with an assigned unit."""
    if is_volunteer_selection_admin(user):
        return True
    return bool(
        getattr(user, "is_unit_in_charge", False) and user.unit_id is not None
    )


def _can_manage_instance_photos(user, instance: TrainingInstance) -> bool:
    """
    Who may upload / delete photographs for a specific batch.

    Admins may manage any batch. Unit In-Charge may manage only batches
    organised by their own unit (matching the instance-list scoping).
    """
    if _is_admin(user):
        return True
    return bool(
        getattr(user, "is_unit_in_charge", False)
        and user.unit_id is not None
        and instance.unit_id == user.unit_id
    )


def _save_programme_with_syllabus(form, formset):
    """
    Persist the Training programme and its syllabus formset in one transaction.

    Blank extra formset rows are marked DELETE so unused empty slots never
    become TrainingSyllabusItem rows. Remaining rows get a sequential
    sort_order so the detail page table matches the form order.
    """
    with transaction.atomic():
        # Save the parent Training first so the formset has a real FK target.
        training = form.save()
        formset.instance = training

        # Walk each bound form: empty extras → DELETE; filled rows → sort_order.
        sort_index = 0
        for item_form in formset.forms:
            cleaned = item_form.cleaned_data
            if not cleaned:
                continue
            if cleaned.get("DELETE") or syllabus_row_is_blank(cleaned):
                # Force DELETE so formset.save() drops blank extras and
                # removes existing rows the admin cleared out.
                cleaned["DELETE"] = True
                continue
            # Write sort_order onto cleaned_data AND the instance so ModelForm.save()
            # does not overwrite it with the hidden field's default (0).
            item_form.cleaned_data["sort_order"] = sort_index
            item_form.instance.sort_order = sort_index
            sort_index += 1

        formset.save()
    return training


class TrainingProgrammeFormsetMixin:
    """
    Shared create/update behaviour: Admin-only gate + syllabus formset wiring.

    CreateView / UpdateView both POST the programme ModelForm and the
    TrainingSyllabusItemFormSet together; this mixin builds the formset,
    validates both, and saves via _save_programme_with_syllabus.
    """

    form_class = TrainingProgrammeForm
    template_name = "training/training_programme_form.html"

    def test_func(self) -> bool:
        return _is_admin(self.request.user)

    def get_syllabus_formset(self, training=None):
        """
        Build the inline syllabus formset bound to POST data (if any).

        On create, training is None until after the parent is saved; the
        formset still validates child fields without a parent PK.
        """
        if self.request.method == "POST":
            return TrainingSyllabusItemFormSet(
                self.request.POST,
                instance=training,
                prefix="syllabus",
            )
        return TrainingSyllabusItemFormSet(instance=training, prefix="syllabus")

    def get_context_data(self, **kwargs):
        # Always expose syllabus_formset so the template can render the table.
        context = super().get_context_data(**kwargs)
        if "syllabus_formset" not in context:
            training = getattr(self, "object", None)
            context["syllabus_formset"] = self.get_syllabus_formset(training)
        return context

    def form_valid(self, form):
        # Parent form is valid — now validate the syllabus table the same way.
        training_for_fs = getattr(self, "object", None)
        formset = self.get_syllabus_formset(training_for_fs)
        if not formset.is_valid():
            # Re-render with both form and formset errors visible.
            return self.render_to_response(
                self.get_context_data(form=form, syllabus_formset=formset),
            )
        self.object = _save_programme_with_syllabus(form, formset)
        return redirect(self.get_success_url())

    def get_success_url(self):
        return reverse_lazy("training:training-detail", kwargs={"pk": self.object.pk})



class TrainingListView(LoginRequiredMixin, ListView):
    """
    Table of Training programmes. Admins see global batch counts; UICs see counts
    only for batches organised by their unit.
    """

    model = Training
    template_name = "training/training_list.html"
    context_object_name = "trainings"

    def get_queryset(self):
        user = self.request.user
        base = Training.objects.all()
        if _is_admin(user):
            return (
                base.annotate(instance_count=Count("instances")).order_by("name")
            )
        if getattr(user, "is_unit_in_charge", False) and user.unit_id:
            return (
                base.annotate(
                    instance_count=Count(
                        "instances",
                        filter=Q(instances__unit_id=user.unit_id),
                    ),
                ).order_by("name")
            )
        return base.annotate(instance_count=Count("instances")).order_by("name")


class TrainingProgrammeCreateView(
    TrainingProgrammeFormsetMixin,
    LoginRequiredMixin,
    UserPassesTestMixin,
    CreateView,
):
    """Admin-only: define a new Training programme (with syllabus) on the website."""

    model = Training

    def form_valid(self, form):
        response = super().form_valid(form)
        messages.success(self.request, "Training programme created.")
        return response


class TrainingProgrammeUpdateView(
    TrainingProgrammeFormsetMixin,
    LoginRequiredMixin,
    UserPassesTestMixin,
    UpdateView,
):
    """Admin-only: edit programme details and syllabus rows on the website."""

    model = Training

    def get_context_data(self, **kwargs):
        # Flag used by the shared template to switch title / submit label.
        context = super().get_context_data(**kwargs)
        context["is_edit"] = True
        return context

    def form_valid(self, form):
        response = super().form_valid(form)
        messages.success(self.request, "Training programme updated.")
        return response


class TrainingDetailView(LoginRequiredMixin, DetailView):
    model = Training
    template_name = "training/training_detail.html"

    def get_queryset(self):
        # Prefetch batches and syllabus so the detail template avoids N+1 queries.
        return Training.objects.prefetch_related(
            "instances__unit",
            "syllabus_items",
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # Template shows an "Edit details" button only for Admin / superuser.
        context["can_edit_programme"] = _is_admin(self.request.user)
        return context


class TrainingInstanceListView(LoginRequiredMixin, ListView):
    """
    Paginated table of training batches. UICs only see batches for their unit;
    Admins see all batches (optional filters).
    """

    model = TrainingInstance
    template_name = "training/instance_list.html"
    context_object_name = "instances"
    paginate_by = 50

    def get_queryset(self):
        qs = (
            TrainingInstance.objects.select_related("training", "unit")
            .annotate(attendance_n=Count("attendances"))
            .order_by("-start_date")
        )

        user = self.request.user
        if not _is_admin(user) and getattr(user, "is_unit_in_charge", False) and user.unit_id:
            qs = qs.filter(unit_id=user.unit_id)

        self.training_id = self.request.GET.get("training", "").strip()
        self.unit_id = self.request.GET.get("unit", "").strip()

        if self.training_id:
            qs = qs.filter(training_id=self.training_id)
        if self.unit_id and _is_admin(user):
            qs = qs.filter(unit_id=self.unit_id)

        return qs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["trainings"] = Training.objects.order_by("name")
        context["selected_training"] = self.training_id
        context["selected_unit"] = self.unit_id
        from civil_defence_app.personnel.models import Unit

        context["units"] = Unit.objects.order_by("name")
        context["is_admin"] = _is_admin(self.request.user)
        context["scope_unit_only"] = (
            not _is_admin(self.request.user)
            and getattr(self.request.user, "is_unit_in_charge", False)
            and self.request.user.unit_id
        )
        return context


class TrainingInstanceCreateView(LoginRequiredMixin, UserPassesTestMixin, FormView):
    """Create a batch and enrol volunteers (autocomplete + chips in template)."""

    form_class = TrainingInstanceWithVolunteersForm
    template_name = "training/training_instance_form.html"

    def test_func(self) -> bool:
        return _can_manage_training_instances(self.request.user)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["user"] = self.request.user
        return kwargs

    def form_valid(self, form):
        with transaction.atomic():
            instance = form.save_instance()
            volunteers = form.cleaned_data["volunteers"]
            TrainingAttendance.objects.bulk_create(
                [
                    TrainingAttendance(
                        volunteer=v,
                        training_instance=instance,
                        enrolled_by=self.request.user,
                    )
                    for v in volunteers
                ],
            )
            # Optional SOI attendees — same batch, separate through-table.
            sois = form.cleaned_data.get("sois") or []
            if sois:
                TrainingSoiAttendance.objects.bulk_create(
                    [
                        TrainingSoiAttendance(
                            soi=s,
                            training_instance=instance,
                            enrolled_by=self.request.user,
                        )
                        for s in sois
                    ],
                )
        soi_bit = f" and {len(sois)} SOI(s)" if sois else ""
        messages.success(
            self.request,
            f"Training batch created with {len(volunteers)} volunteer(s){soi_bit} enrolled.",
        )
        return redirect("training:instance-detail", pk=instance.pk)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["is_admin"] = _is_admin(self.request.user)
        return context


class VolunteerSearchView(LoginRequiredMixin, UserPassesTestMixin, View):
    """
    JSON helper for jQuery UI Autocomplete (kept under training: for template URLs).

    Delegates to the shared personnel search helper so Admin = statewide and
    UIC = managed unit tree (own unit + descendants), matching Incident/Bandobust.
    """

    def test_func(self) -> bool:
        # Same gate as personnel:volunteer-search (Admin or UIC with a unit).
        return can_search_volunteers_for_selection(self.request.user)

    def handle_no_permission(self):
        # Anonymous users must hit LoginRequiredMixin behaviour (redirect to login),
        # not return JSON — otherwise our JSON body overrides the redirect chain.
        if not self.request.user.is_authenticated:
            return LoginRequiredMixin.handle_no_permission(self)
        return JsonResponse({"results": [], "detail": "forbidden"}, status=403)

    def get(self, request, *args, **kwargs):
        # UIC scope uses request.user.unit as the managed-tree root.
        results = search_active_volunteers(
            request.user,
            request.GET.get("q", ""),
            unit=getattr(request.user, "unit", None),
        )
        return JsonResponse({"results": results})


class TrainingInstanceDetailView(LoginRequiredMixin, DetailView):
    model = TrainingInstance
    template_name = "training/instance_detail.html"

    def get_queryset(self):
        # Prefetch attendance (+ enrolled_by for audit column) and photographs.
        # Volunteer rows are ordered A–Z by name so the attendance table matches
        # other volunteer lists (personnel / incident / bandobust). SOI rows use
        # the same rule for consistency on the same page.
        return (
            TrainingInstance.objects.select_related("training", "unit")
            .prefetch_related(
                Prefetch(
                    "attendances",
                    queryset=TrainingAttendance.objects.select_related(
                        "volunteer",
                        "enrolled_by",
                    ).order_by(*assignment_volunteer_name_order()),
                ),
                Prefetch(
                    "soi_attendances",
                    queryset=TrainingSoiAttendance.objects.select_related(
                        "soi",
                        "enrolled_by",
                    ).order_by(Lower("soi__name")),
                ),
                "photos",
            )
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # Ordered list for the Bootstrap carousel (matches model Meta.ordering).
        context["photo_list"] = list(self.object.photos.all())
        # Show "Manage photographs" only when this user may upload/delete.
        context["can_manage_photos"] = _can_manage_instance_photos(
            self.request.user,
            self.object,
        )
        # Same gate as photos: Admin any batch; UIC only their unit's batches.
        context["can_edit_instance"] = _can_manage_instance_photos(
            self.request.user,
            self.object,
        )
        return context


class TrainingInstanceUpdateView(LoginRequiredMixin, UserPassesTestMixin, UpdateView):
    """
    Edit batch metadata (especially start/end dates for Training days wages)
    and add/remove enrolled volunteers / SOIs with the same chip UI as create.
    """

    model = TrainingInstance
    form_class = TrainingInstanceEditForm
    template_name = "training/training_instance_edit.html"
    context_object_name = "traininginstance"

    def setup(self, request, *args, **kwargs):
        super().setup(request, *args, **kwargs)
        # Resolve early so test_func can scope UIC to this batch's unit.
        self.object = get_object_or_404(
            TrainingInstance.objects.select_related("training", "unit"),
            pk=kwargs["pk"],
        )

    def test_func(self) -> bool:
        return _can_manage_instance_photos(self.request.user, self.object)

    def get_object(self, queryset=None):
        return self.object

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["user"] = self.request.user
        return kwargs

    def get_success_url(self):
        return reverse_lazy(
            "training:instance-detail",
            kwargs={"pk": self.object.pk},
        )

    def form_valid(self, form):
        # Save metadata and sync attendance in one transaction so a failed
        # attendance write cannot leave dates updated without enrolment changes.
        with transaction.atomic():
            self.object = form.save()
            vols_added, vols_removed, sois_added, sois_removed = form.sync_attendance(
                enrolled_by=self.request.user,
            )

        # Build a short summary so editors see that enrolment changed, not only dates.
        bits = ["Training batch updated."]
        if vols_added or vols_removed:
            bits.append(
                f"Volunteers: +{vols_added} / −{vols_removed}.",
            )
        if sois_added or sois_removed:
            bits.append(
                f"SOIs: +{sois_added} / −{sois_removed}.",
            )
        if not (vols_added or vols_removed or sois_added or sois_removed):
            bits.append(
                "Dated batches count toward Training days on each enrolled "
                "volunteer's service log.",
            )
        messages.success(self.request, " ".join(bits))
        return redirect(self.get_success_url())


class TrainingInstancePhotoManageView(LoginRequiredMixin, UserPassesTestMixin, View):
    """
    Website form to add photographs to a batch and delete existing ones.

    GET  — render upload form + thumbnail grid of current photos.
    POST action=upload — create TrainingInstancePhoto rows from FILES.
    POST action=delete — remove selected photo PKs (and their files).
    """

    template_name = "training/instance_photo_form.html"

    def setup(self, request, *args, **kwargs):
        # Load the parent batch once so test_func / handlers share it.
        super().setup(request, *args, **kwargs)
        self.instance = get_object_or_404(
            TrainingInstance.objects.select_related("training", "unit"),
            pk=kwargs["pk"],
        )

    def test_func(self) -> bool:
        return _can_manage_instance_photos(self.request.user, self.instance)

    def get(self, request, *args, **kwargs):
        return self._render(TrainingInstancePhotoUploadForm())

    def post(self, request, *args, **kwargs):
        # Two actions share one URL; the hidden "action" field picks the path.
        action = request.POST.get("action", "upload").strip()
        if action == "delete":
            return self._handle_delete(request)
        return self._handle_upload(request)

    def _handle_upload(self, request):
        """
        Validate the upload form and create one photo row per selected file.

        request.FILES.getlist("images") returns every file chosen in the
        multi-select picker (the form field name matches the widget).
        """
        form = TrainingInstancePhotoUploadForm(request.POST, request.FILES)
        if not form.is_valid():
            return self._render(form)

        files = request.FILES.getlist("images")
        if not files:
            messages.warning(request, "No photographs were selected for upload.")
            return redirect(
                "training:instance-photo-manage",
                pk=self.instance.pk,
            )

        caption = form.cleaned_data.get("caption") or ""
        # Next sort_order continues after the current highest so new photos
        # appear at the end of the carousel.
        next_order = (
            self.instance.photos.order_by("-sort_order")
            .values_list("sort_order", flat=True)
            .first()
        )
        start_order = 0 if next_order is None else next_order + 1

        # Reject non-image filenames early (browser accept= is not authoritative).
        created = 0
        skipped = 0
        for index, uploaded in enumerate(files):
            ext = Path(uploaded.name).suffix.lower()
            if ext not in TrainingInstancePhoto.IMAGE_EXTENSIONS:
                skipped += 1
                continue
            TrainingInstancePhoto.objects.create(
                training_instance=self.instance,
                image=uploaded,
                caption=caption,
                uploaded_by=request.user,
                sort_order=start_order + created,
            )
            created += 1

        if created:
            messages.success(
                request,
                f"{created} photograph(s) added to this training batch.",
            )
        if skipped:
            messages.warning(
                request,
                f"{skipped} file(s) skipped (only JPEG, PNG, GIF, WebP allowed).",
            )
        if not created and not skipped:
            messages.warning(request, "No photographs were uploaded.")
        return redirect("training:instance-photo-manage", pk=self.instance.pk)

    def _handle_delete(self, request):
        """
        Delete photographs whose PKs were checked on the manage form.

        Only photos belonging to this batch are considered (scoped filter),
        so a forged PK from another batch cannot be deleted here.
        """
        raw_ids = request.POST.getlist("photo_ids")
        try:
            photo_ids = [int(pk) for pk in raw_ids]
        except (TypeError, ValueError):
            photo_ids = []

        if not photo_ids:
            messages.warning(request, "No photographs were selected for deletion.")
            return redirect(
                "training:instance-photo-manage",
                pk=self.instance.pk,
            )

        # Collect files before deleting rows so we can remove storage objects.
        photos = list(
            TrainingInstancePhoto.objects.filter(
                training_instance=self.instance,
                pk__in=photo_ids,
            ),
        )
        deleted = 0
        for photo in photos:
            # Delete the file from storage first, then the DB row.
            if photo.image:
                photo.image.delete(save=False)
            photo.delete()
            deleted += 1

        messages.success(request, f"{deleted} photograph(s) deleted.")
        return redirect("training:instance-photo-manage", pk=self.instance.pk)

    def _render(self, form):
        """Shared GET / invalid-POST template response."""
        return render(
            self.request,
            self.template_name,
            {
                "traininginstance": self.instance,
                "form": form,
                "photos": self.instance.photos.all(),
            },
        )


# ─────────────────────────────────────────────────────────────────────────────
# COVERAGE SUMMARY — ALL UNITS (Admin landing) / UIC redirect to own unit
# ─────────────────────────────────────────────────────────────────────────────

class TrainingCoverageSummaryView(LoginRequiredMixin, TemplateView):
    """
    One table: every district unit with volunteer counts and how many
    volunteers have structured TrainingAttendance rows (from seed/import).

    Admins see the full state.  UICs are redirected to TrainingUnitSummaryView
    for their own unit only — a single-row state-wide table is not useful.
    """

    template_name = "training/coverage_summary.html"

    def get(self, request, *args, **kwargs):
        user = request.user
        is_admin = user.is_superuser or getattr(user, "is_admin_role", False)
        if not is_admin and getattr(user, "is_unit_in_charge", False) and user.unit_id:
            return redirect("training:training-unit-summary", unit_pk=user.unit_id)
        return super().get(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        from civil_defence_app.personnel.models import Unit

        units = (
            Unit.objects.annotate(
                volunteer_active=Count(
                    "volunteers",
                    filter=Q(volunteers__is_active=True),
                ),
                volunteers_with_basic=Count(
                    "volunteers",
                    filter=Q(
                        volunteers__training_attendances__training_instance__training__training_type=(
                            TrainingType.BASIC
                        ),
                    ),
                    distinct=True,
                ),
                volunteers_with_special=Count(
                    "volunteers",
                    filter=Q(
                        volunteers__training_attendances__training_instance__training__training_type__in=[
                            TrainingType.ADVANCED,
                            TrainingType.SPECIALIZED,
                            TrainingType.REFRESHER,
                        ],
                    ),
                    distinct=True,
                ),
                attendance_links=Count("volunteers__training_attendances"),
            )
            .order_by("name")
        )

        context["units"] = units
        context["grand_volunteers"] = sum(u.volunteer_active for u in units)
        context["grand_basic"] = sum(u.volunteers_with_basic for u in units)
        context["grand_special"] = sum(u.volunteers_with_special for u in units)
        context["grand_attendance"] = sum(u.attendance_links for u in units)

        context["all_units"] = Unit.objects.order_by("name")

        return context


# ─────────────────────────────────────────────────────────────────────────────
# UNIT SUMMARY — per-programme attendance counts for one district
# ─────────────────────────────────────────────────────────────────────────────

class TrainingUnitSummaryView(LoginRequiredMixin, UserPassesTestMixin, TemplateView):
    """
    Drill-down: for one Unit, show each Training programme that has at least
    one TrainingAttendance from a volunteer in this unit, with counts.

    Access: Admin (any unit) or UIC (own unit only).
    """

    template_name = "training/unit_training_summary.html"

    def setup(self, request, *args, **kwargs):
        super().setup(request, *args, **kwargs)
        from civil_defence_app.personnel.models import Unit

        self.unit = get_object_or_404(Unit, pk=kwargs["unit_pk"])

    def test_func(self) -> bool:
        user = self.request.user
        if user.is_superuser or getattr(user, "is_admin_role", False):
            return True
        return (
            getattr(user, "is_unit_in_charge", False)
            and user.unit_id == self.unit.pk
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["unit"] = self.unit

        from civil_defence_app.personnel.models import Unit

        context["all_units"] = Unit.objects.order_by("name")

        programmes = (
            Training.objects.annotate(
                attendance_count=Count(
                    "instances__attendances",
                    filter=Q(instances__attendances__volunteer__unit_id=self.unit.pk),
                ),
            )
            .filter(attendance_count__gt=0)
            .order_by("training_type", "name")
        )
        context["programmes"] = programmes

        from civil_defence_app.personnel.models import Volunteer

        context["volunteer_active_count"] = Volunteer.objects.filter(
            unit=self.unit,
            is_active=True,
        ).count()

        return context
