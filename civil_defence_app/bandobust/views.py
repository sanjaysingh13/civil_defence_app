"""
Bandobust views — list, create, detail, edit, lock/unlock, delete.

Create always leaves ``is_locked=True``. UIC cannot edit locked records.
Admin may unlock, edit (append volunteers/equipment, change dates), re-lock,
or delete.
"""

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.mixins import UserPassesTestMixin
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Prefetch
from django.shortcuts import get_object_or_404
from django.shortcuts import redirect
from django.shortcuts import render
from django.urls import reverse_lazy
from django.views.generic import DeleteView
from django.views.generic import DetailView
from django.views.generic import ListView
from django.views.generic import View

from civil_defence_app.equipment.models import BandobustEquipment
from civil_defence_app.personnel.volunteer_scope import assignment_volunteer_name_order
from civil_defence_app.personnel.volunteer_scope import is_volunteer_selection_admin

from .forms import BandobustDutyForm
from .models import BandobustAssignment
from .models import BandobustDuty
from .permissions import can_change_bandobust
from .permissions import can_create_bandobust
from .permissions import can_delete_bandobust
from .permissions import can_unlock_bandobust
from .permissions import is_bandobust_admin


class BandobustCreateRequiredMixin(UserPassesTestMixin):
    """Restrict create to Admin or UIC with an assigned unit."""

    def test_func(self) -> bool:
        user = self.request.user
        return is_bandobust_admin(user) or (
            getattr(user, "is_unit_in_charge", False) and user.unit_id is not None
        )

    def handle_no_permission(self):
        if self.request.user.is_authenticated:
            messages.error(
                self.request,
                "You must be an Admin or a Unit In-Charge with an assigned unit "
                "to log Bandobust detailment.",
            )
            return redirect("bandobust:bandobust-list")
        return super().handle_no_permission()


class BandobustListView(LoginRequiredMixin, ListView):
    """Paginated Bandobust table with optional title/unit filters."""

    model = BandobustDuty
    template_name = "bandobust/bandobust_list.html"
    context_object_name = "duties"
    paginate_by = 50

    def get_queryset(self):
        qs = BandobustDuty.objects.select_related("unit", "created_by")
        self.q = self.request.GET.get("q", "").strip()
        self.unit_id = self.request.GET.get("unit", "").strip()
        if self.q:
            qs = qs.filter(title__icontains=self.q)
        if self.unit_id:
            qs = qs.filter(unit_id=self.unit_id)
        return qs.order_by("-start_date", "-created_at")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["q"] = self.q
        context["selected_unit"] = self.unit_id
        from civil_defence_app.personnel.models import Unit

        context["units"] = Unit.objects.order_by("name")
        context["can_create"] = is_bandobust_admin(self.request.user) or (
            getattr(self.request.user, "is_unit_in_charge", False)
            and self.request.user.unit_id is not None
        )
        return context


class BandobustDetailView(LoginRequiredMixin, DetailView):
    """Show title, dates, volunteers, equipment, lock state, Admin actions."""

    model = BandobustDuty
    template_name = "bandobust/bandobust_detail.html"
    context_object_name = "duty"

    def get_queryset(self):
        # Prefetch assignments ordered by volunteer name so the detail table is
        # alphabetical (Meta.ordering on BandobustAssignment is by assigned_at).
        return BandobustDuty.objects.select_related(
            "unit",
            "created_by",
        ).prefetch_related(
            Prefetch(
                "assignments",
                queryset=BandobustAssignment.objects.select_related(
                    "volunteer",
                    "assigned_by",
                ).order_by(*assignment_volunteer_name_order()),
            ),
            "equipment_allocations__equipment",
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        user = self.request.user
        duty = self.object
        context["can_edit"] = can_change_bandobust(user, duty)
        context["can_unlock"] = can_unlock_bandobust(user, duty)
        context["can_delete"] = can_delete_bandobust(user, duty)
        return context


class BandobustCreateView(BandobustCreateRequiredMixin, LoginRequiredMixin, View):
    """
    GET blank form / POST create duty + assignments + equipment.

    Always saves with ``is_locked=True`` so UIC cannot reopen detailment.
    """

    template_name = "bandobust/bandobust_form.html"

    def _selected_unit(self, data=None):
        if not is_bandobust_admin(self.request.user):
            return self.request.user.unit
        raw_unit_id = (
            data.get("unit")
            if data is not None
            else self.request.GET.get("unit")
        )
        if not raw_unit_id:
            return None
        from civil_defence_app.personnel.models import Unit

        return Unit.objects.filter(pk=raw_unit_id).first()

    def _get_form(self, data=None):
        # Admin / CCDTI UIC: statewide resources; other UIC: managed tree.
        # Owning-unit picker remains Admin-only.
        return BandobustDutyForm(
            data=data,
            unit=self._selected_unit(data),
            allow_unit_selection=is_bandobust_admin(self.request.user),
            statewide_resources=is_volunteer_selection_admin(self.request.user),
            is_edit=False,
        )

    def get(self, request, *args, **kwargs):
        return render(
            request,
            self.template_name,
            {
                "form": self._get_form(),
                "can_select_unit": is_bandobust_admin(request.user),
                "is_edit": False,
            },
        )

    def post(self, request, *args, **kwargs):
        form = self._get_form(data=request.POST)
        if not form.is_valid():
            return render(
                request,
                self.template_name,
                {
                    "form": form,
                    "can_select_unit": is_bandobust_admin(request.user),
                    "is_edit": False,
                },
            )

        with transaction.atomic():
            duty = form.save(commit=False)
            selected_unit = (
                form.cleaned_data["unit"]
                if is_bandobust_admin(request.user)
                else request.user.unit
            )
            if not can_create_bandobust(request.user, selected_unit):
                raise PermissionDenied
            duty.unit = selected_unit
            duty.created_by = request.user
            duty.is_locked = True
            duty.save()

            for volunteer in form.cleaned_data["volunteers"]:
                BandobustAssignment.objects.create(
                    bandobust=duty,
                    volunteer=volunteer,
                    assigned_by=request.user,
                )

            for equipment in form.cleaned_data.get("equipment_items") or []:
                BandobustEquipment.objects.create(
                    bandobust=duty,
                    equipment=equipment,
                )

        messages.success(
            request,
            f"Bandobust {duty.bandobust_number} recorded and locked.",
        )
        return redirect("bandobust:bandobust-detail", pk=duty.pk)


class BandobustEditView(LoginRequiredMixin, View):
    """
    Admin (or UIC when unlocked) may change dates/title and append resources.

    Does not remove existing assignments; appends newly selected volunteers /
    equipment only.
    """

    template_name = "bandobust/bandobust_form.html"

    def dispatch(self, request, *args, **kwargs):
        self.duty = get_object_or_404(
            BandobustDuty.objects.select_related("unit"),
            pk=kwargs["pk"],
        )
        if not can_change_bandobust(request.user, self.duty):
            messages.error(
                request,
                "This Bandobust is locked. Ask an Admin to unlock it before editing.",
            )
            return redirect("bandobust:bandobust-detail", pk=self.duty.pk)
        return super().dispatch(request, *args, **kwargs)

    def _get_form(self, data=None):
        assigned_vol_ids = list(
            self.duty.assignments.values_list("volunteer_id", flat=True),
        )
        allocated_eq_ids = list(
            self.duty.equipment_allocations.values_list("equipment_id", flat=True),
        )
        return BandobustDutyForm(
            data=data,
            instance=self.duty,
            unit=self.duty.unit,
            allow_unit_selection=False,
            statewide_resources=is_volunteer_selection_admin(self.request.user),
            is_edit=True,
            exclude_volunteer_ids=assigned_vol_ids,
            exclude_equipment_ids=allocated_eq_ids,
        )

    def get(self, request, *args, **kwargs):
        return render(
            request,
            self.template_name,
            {
                "form": self._get_form(),
                "duty": self.duty,
                "can_select_unit": False,
                "is_edit": True,
            },
        )

    def post(self, request, *args, **kwargs):
        form = self._get_form(data=request.POST)
        if not form.is_valid():
            return render(
                request,
                self.template_name,
                {
                    "form": form,
                    "duty": self.duty,
                    "can_select_unit": False,
                    "is_edit": True,
                },
            )

        with transaction.atomic():
            duty = form.save(commit=False)
            duty.save()

            for volunteer in form.cleaned_data.get("volunteers") or []:
                BandobustAssignment.objects.get_or_create(
                    bandobust=duty,
                    volunteer=volunteer,
                    defaults={"assigned_by": request.user},
                )

            for equipment in form.cleaned_data.get("equipment_items") or []:
                BandobustEquipment.objects.get_or_create(
                    bandobust=duty,
                    equipment=equipment,
                )

        messages.success(request, f"Bandobust {duty.bandobust_number} updated.")
        return redirect("bandobust:bandobust-detail", pk=duty.pk)


class BandobustUnlockView(LoginRequiredMixin, View):
    """Admin-only POST to set is_locked=False."""

    def post(self, request, pk):
        duty = get_object_or_404(BandobustDuty, pk=pk)
        if not can_unlock_bandobust(request.user, duty):
            raise PermissionDenied
        duty.is_locked = False
        duty.save(update_fields=["is_locked", "updated_at"])
        messages.success(request, f"{duty.bandobust_number} unlocked for editing.")
        return redirect("bandobust:bandobust-detail", pk=duty.pk)


class BandobustLockView(LoginRequiredMixin, View):
    """Admin-only POST to set is_locked=True after corrections."""

    def post(self, request, pk):
        duty = get_object_or_404(BandobustDuty, pk=pk)
        if not can_unlock_bandobust(request.user, duty):
            raise PermissionDenied
        duty.is_locked = True
        duty.save(update_fields=["is_locked", "updated_at"])
        messages.success(request, f"{duty.bandobust_number} locked again.")
        return redirect("bandobust:bandobust-detail", pk=duty.pk)


class BandobustDeleteView(LoginRequiredMixin, DeleteView):
    """Confirm + delete a Bandobust (Admin always; UIC only if unlocked)."""

    model = BandobustDuty
    template_name = "bandobust/confirm_delete.html"
    success_url = reverse_lazy("bandobust:bandobust-list")
    context_object_name = "object"

    def dispatch(self, request, *args, **kwargs):
        self.object = self.get_object()
        if not can_delete_bandobust(request.user, self.object):
            messages.error(
                request,
                "You cannot delete this Bandobust while it is locked.",
            )
            return redirect("bandobust:bandobust-detail", pk=self.object.pk)
        return super().dispatch(request, *args, **kwargs)

    def delete(self, request, *args, **kwargs):
        messages.success(request, "Bandobust deleted.")
        return super().delete(request, *args, **kwargs)
