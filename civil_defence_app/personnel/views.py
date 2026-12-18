"""
Personnel app views.

We use Django's generic class-based views (ListView, DetailView) instead of
writing the list/detail logic from scratch.  These base classes provide:
  - ListView  : fetches a queryset, paginates it, passes it to a template
  - DetailView: fetches a single object by pk, passes it to a template

LoginRequiredMixin redirects anonymous visitors to the login page before
allowing access to any view that inherits from it.

get_queryset() lets us customise which rows are returned (e.g. apply search
filters from GET parameters).

get_context_data() lets us pass extra variables to the template on top of
the default ones (the paginated list / single object).
"""

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.mixins import UserPassesTestMixin
from django.core.exceptions import PermissionDenied
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.mail import EmailMessage
from django.db.models import Exists
from django.db.models import OuterRef
from django.db.models import Q
from django.http import HttpResponse
from django.http import HttpResponseBadRequest
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django.views import View
from django.views.generic import CreateView
from django.views.generic import DetailView
from django.views.generic import ListView
from django.views.generic import TemplateView
from django.views.generic import UpdateView

from civil_defence_app.incidents.models import IncidentAssignment
from civil_defence_app.incidents.models import IncidentAssignmentRole
from civil_defence_app.incidents.models import IncidentType
from civil_defence_app.training.models import TrainingAttendance
from civil_defence_app.training.models import TrainingType
from civil_defence_app.users.models import UserRole

from .forms import OfficeDutyEmailUICForm
from .forms import OfficeDutyMonthlySelectorForm
from .forms import OfficeDutyMonthlyStatusFilterForm
from .forms import OfficeDutyMonthlyUploadForm
from .forms import SoiForm
from .forms import VolunteerDeRosterForm
from .forms import VolunteerForm
from .models import OfficeDutyMonthSubmission
from .models import Soi
from .models import Volunteer
from .office_duty_csv import apply_office_duty_csv_upload
from .office_duty_csv import build_office_duty_template_csv_bytes
from .permissions import can_access_office_duty_csv_workflow
from .permissions import can_create_office_duty
from .permissions import is_personnel_admin
from .resource_scope import search_available_vehicles
from .resource_scope import search_functional_equipment
from .service_log import build_service_log_rows
from .service_log import build_year_summary
from .soi_scope import active_sois_queryset
from .soi_scope import can_search_sois_for_selection
from .soi_scope import search_active_sois
from .volunteer_scope import can_search_volunteers_for_selection
from .volunteer_scope import is_volunteer_selection_admin
from .volunteer_scope import search_active_volunteers
from .volunteer_scope import volunteer_name_order
from civil_defence_app.units.models import Unit

User = get_user_model()


# ─────────────────────────────────────────────────────────────────────────────
# PERSONNEL ACTION HELPERS (de-roster still allows Django superuser)
# ─────────────────────────────────────────────────────────────────────────────


def is_personnel_admin_user(user) -> bool:
    """
    State Admin role or Django superuser.

    Used for de-roster / reinstate. Office-duty CSV create uses
    ``permissions.is_personnel_admin`` (ADMIN role only) to match incidents.
    """
    return bool(
        user.is_authenticated
        and (user.is_superuser or getattr(user, "is_admin_role", False)),
    )


def can_deroster_volunteer(user, volunteer) -> bool:
    """
    De-rostering is limited to state Admins (or superuser) and to Unit
    In-Charge users for volunteers in their own unit — same boundary as other
    personnel actions (office duty CSV, etc.).
    """
    if not user.is_authenticated:
        return False
    if user.is_superuser or is_personnel_admin_user(user):
        return True
    return bool(
        getattr(user, "is_unit_in_charge", False)
        and user.unit_id
        and user.unit_id == volunteer.unit_id,
    )


def can_manage_volunteer_roster(user) -> bool:
    """
    Return whether ``user`` may open the volunteer create / update forms.

    Statewide operators (application Admin, superuser, CCDTI UIC) may manage
    any unit. A regular Unit In-Charge needs an assigned unit so the form can
    pin new rows to that unit. Volunteer-role logins cannot manage the roster.
    """
    if is_volunteer_selection_admin(user):
        return True
    return bool(
        getattr(user, "is_authenticated", False)
        and getattr(user, "is_unit_in_charge", False)
        and getattr(user, "unit_id", None) is not None,
    )


def can_edit_volunteer(user, volunteer) -> bool:
    """
    Return whether ``user`` may edit this volunteer's roster fields.

    Same unit boundary as de-roster: Admin/statewide → any volunteer; UIC →
    only people posted to ``user.unit``.
    """
    if not can_manage_volunteer_roster(user):
        return False
    if is_volunteer_selection_admin(user):
        return True
    return bool(
        getattr(user, "unit_id", None) is not None
        and volunteer.unit_id == user.unit_id,
    )


def can_add_volunteer_to_unit(user, unit) -> bool:
    """
    Return whether ``user`` may create a volunteer posted to ``unit``.

    Admin/statewide may pick any unit. A UIC may only add to their own unit
    (child districts keep their own UIC for local recruiting).
    """
    if unit is None or not can_manage_volunteer_roster(user):
        return False
    if is_volunteer_selection_admin(user):
        return True
    return getattr(user, "unit_id", None) == unit.pk


def volunteers_manageable_queryset(user):
    """
    Volunteers the operator may update (includes inactive / de-rostered rows).

    List/detail remain readable more widely; create/update must not leak a
    foreign-unit PK through a forged URL.
    """
    base = Volunteer.objects.select_related("unit")
    if is_volunteer_selection_admin(user):
        return base
    if (
        getattr(user, "is_unit_in_charge", False)
        and getattr(user, "unit_id", None) is not None
    ):
        return base.filter(unit_id=user.unit_id)
    return Volunteer.objects.none()


# ─────────────────────────────────────────────────────────────────────────────
# VOLUNTEER LIST — incident / training text search
# ─────────────────────────────────────────────────────────────────────────────


def choice_codes_containing(choices, text: str) -> list[str]:
    """
    Return the stored codes of a Django TextChoices list that mention ``text``.

    Roles and types are saved as short codes (``SCUBA_DIVER``, ``FLOOD``),
    while the page shows the human label ("Scuba Diver", "Flood"). A search
    for "diver" has to hit both the code and the label, and underscores in
    the code are treated as spaces so "scuba diver" still matches
    ``SCUBA_DIVER``.
    """
    # casefold() is the Unicode-aware form of lowercasing, so "Diver" and
    # "diver" compare as the same letters.
    needle = text.casefold()
    matched_codes: list[str] = []
    for code, label in choices:
        # Three haystacks cover: the raw code, the code with spaces, and the
        # label operators actually read on incident and training screens.
        haystacks = (
            str(code).casefold(),
            str(code).replace("_", " ").casefold(),
            str(label).casefold(),
        )
        if any(needle in haystack for haystack in haystacks):
            matched_codes.append(code)
    return matched_codes


def filter_volunteers_by_incident_or_training(queryset, text: str):
    """
    Keep volunteers whose own incidents or training mention ``text``.

    "Own" means the volunteer was assigned to that incident, attended that
    training batch, or the words sit in the raw basic / special training
    text stored on the volunteer row (the import trail, which often has no
    separate attendance row yet).

    ``Exists`` subqueries answer "is there at least one matching row?" without
    joining those rows onto the volunteer list. A join would repeat a
    volunteer once per matching incident and break pagination counts.
    """
    needle = (text or "").strip()
    if not needle:
        return queryset

    # Incident side: the assignment row (role + notes) and the incident the
    # volunteer was actually sent to (title, narrative, place, type).
    incident_match = (
        Q(notes__icontains=needle)
        | Q(incident__title__icontains=needle)
        | Q(incident__description__icontains=needle)
        | Q(incident__location_text__icontains=needle)
        | Q(incident__final_report__icontains=needle)
        | Q(incident__incident_number__icontains=needle)
    )
    role_codes = choice_codes_containing(IncidentAssignmentRole.choices, needle)
    if role_codes:
        incident_match |= Q(role__in=role_codes)
    incident_type_codes = choice_codes_containing(IncidentType.choices, needle)
    if incident_type_codes:
        incident_match |= Q(incident__incident_type__in=incident_type_codes)

    # OuterRef("pk") points at the Volunteer row currently being tested, so
    # the subquery only looks at that person's assignments.
    has_matching_incident = IncidentAssignment.objects.filter(
        volunteer_id=OuterRef("pk"),
    ).filter(incident_match)

    # Training side: attendance notes, the batch (venue, instructor, notes),
    # and the programme (name, description, type). Syllabus subjects are a
    # separate Exists below: folding them into this OR would inner-join the
    # syllabus table and hide a matching programme that has no syllabus rows.
    training_match = (
        Q(notes__icontains=needle)
        | Q(training_instance__notes__icontains=needle)
        | Q(training_instance__location__icontains=needle)
        | Q(training_instance__instructor__icontains=needle)
        | Q(training_instance__batch_no__icontains=needle)
        | Q(training_instance__training__name__icontains=needle)
        | Q(training_instance__training__description__icontains=needle)
        | Q(training_instance__training__objective__icontains=needle)
    )
    training_type_codes = choice_codes_containing(TrainingType.choices, needle)
    if training_type_codes:
        training_match |= Q(
            training_instance__training__training_type__in=training_type_codes,
        )

    has_matching_training = TrainingAttendance.objects.filter(
        volunteer_id=OuterRef("pk"),
    ).filter(training_match)

    # A syllabus line such as "Scuba diver practical" counts even when the
    # programme title itself does not contain the search text.
    has_matching_syllabus = TrainingAttendance.objects.filter(
        volunteer_id=OuterRef("pk"),
        training_instance__training__syllabus_items__subject__icontains=needle,
    )

    # Raw training paragraphs live on Volunteer itself, not on an attendance row.
    raw_training_text = Q(special_training_details__icontains=needle) | Q(
        basic_training_details__icontains=needle,
    )

    return queryset.filter(
        Exists(has_matching_incident)
        | Exists(has_matching_training)
        | Exists(has_matching_syllabus)
        | raw_training_text,
    )


# ─────────────────────────────────────────────────────────────────────────────
# VOLUNTEER VIEWS
# ─────────────────────────────────────────────────────────────────────────────


class VolunteerListView(LoginRequiredMixin, ListView):
    """
    Paginated, searchable, filterable table of all volunteers.

    Supported GET parameters:
      ?q=<name>           — case-insensitive name search
      ?experience=<text>  — volunteers with this text in an incident or training
      ?unit=<id>          — filter to a specific unit
      ?gender=<M|F>       — filter by gender
    """

    model = Volunteer
    template_name = "personnel/volunteer_list.html"
    context_object_name = "volunteers"
    paginate_by = 50  # 50 rows per page keeps the page fast

    def get_queryset(self):
        # Alphabetical by volunteer name across all units (case-insensitive so
        # mixed-case names still sort A–Z). Unit name is only a tiebreaker.
        qs = (
            Volunteer.objects.select_related("unit")  # joins Unit in a single SQL query
            .filter(is_active=True)
            .order_by(*volunteer_name_order())
        )

        self.q = self.request.GET.get("q", "").strip()
        # Free-text search across incidents this volunteer worked and training
        # they attended (role labels, titles, notes, programme names, …).
        self.experience = self.request.GET.get("experience", "").strip()
        self.unit_id = self.request.GET.get("unit", "").strip()
        self.gender = self.request.GET.get("gender", "").strip()

        if self.q:
            qs = qs.filter(name__icontains=self.q)
        if self.experience:
            qs = filter_volunteers_by_incident_or_training(qs, self.experience)
        if self.unit_id:
            qs = qs.filter(unit_id=self.unit_id)
        if self.gender:
            qs = qs.filter(gender=self.gender)

        return qs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # Pass filter state back so the template can pre-fill the form
        # and build correct pagination URLs that preserve the filters.
        context["q"] = self.q
        context["experience"] = self.experience
        context["selected_unit"] = self.unit_id
        context["selected_gender"] = self.gender
        context["units"] = Unit.objects.order_by("name")
        context["total_count"] = self.get_queryset().count()
        # Add-volunteer button: Admin / UIC with a unit; hidden for volunteer-role.
        context["can_manage"] = can_manage_volunteer_roster(self.request.user)
        return context


class VolunteerDetailView(LoginRequiredMixin, DetailView):
    """
    Full detail card for a single Volunteer.

    Adds a combined service log: incident duty periods (QRT experience and
    extraordinary wage days), monthly Office/QRT CSV duty, Bandobust ranges,
    and Training attendance. Year totals for days served use Office + QRT +
    Bandobust + Training + Extraordinary.
    """

    model = Volunteer
    template_name = "personnel/volunteer_detail.html"

    def get_queryset(self):
        # Prefetch the assigners so the deployment log can show who authorized
        # each duty without N+1 queries (incident UIC/Admin, CSV uploader, or
        # Bandobust creator).
        return Volunteer.objects.select_related("unit").prefetch_related(
            "training_attendances__training_instance__training",
            "training_attendances__enrolled_by",
            "incident_assignments__incident",
            "incident_assignments__assigned_by",
            "incident_assignments__periods",
            "office_duty_months__recorded_by",
            "bandobust_assignments__bandobust",
            "bandobust_assignments__assigned_by",
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        vol = self.object
        rows = build_service_log_rows(vol)
        context["service_log_rows"] = rows
        context["service_year_summary"] = build_year_summary(rows)
        # Admin / owning UIC: de-roster modal when active; reinstate modal when inactive.
        context["can_deroster_volunteer"] = can_deroster_volunteer(
            self.request.user,
            vol,
        )
        # Edit roster fields (name, contact, IDs, …) — same unit gate as create.
        context["can_edit_volunteer"] = can_edit_volunteer(self.request.user, vol)
        return context


class VolunteerDeRosterView(LoginRequiredMixin, View):
    """
    POST-only: set is_active=False and store de-roster date + reason.

    Anonymous users never reach here (LoginRequiredMixin). Authenticated users
    who are not Admin/UIC for this volunteer's unit get HTTP 403.
    """

    http_method_names = ["post"]

    def post(self, request, *args, **kwargs):
        # Resolve the volunteer from the URL primary key; 404 if missing.
        volunteer = get_object_or_404(
            Volunteer.objects.select_related("unit"), pk=kwargs["pk"]
        )
        # Authorisation: same rule as office-duty CSV — Admin/superuser or UIC of this unit only.
        if not can_deroster_volunteer(request.user, volunteer):
            raise PermissionDenied
        # Idempotent guard: inactive rows cannot be "de-rostered" again from this endpoint.
        if not volunteer.is_active:
            messages.info(request, "This volunteer is already de-rostered or inactive.")
            return redirect("personnel:volunteer-detail", pk=volunteer.pk)

        # Validate POST body (date + minimum-length reason); on failure, flash errors and stay on detail.
        form = VolunteerDeRosterForm(request.POST)
        if not form.is_valid():
            for _field, errs in form.errors.items():
                for err in errs:
                    messages.error(request, err)
            return redirect("personnel:volunteer-detail", pk=volunteer.pk)

        # Persist soft removal + audit fields; full save() updates TimeStampedModel.updated_at.
        volunteer.is_active = False
        volunteer.derostered_on = form.cleaned_data["derostered_on"]
        volunteer.deroster_reason = form.cleaned_data["deroster_reason"].strip()
        volunteer.save()
        messages.success(
            request,
            f"{volunteer.name} has been de-rostered from active service.",
        )
        return redirect("personnel:volunteer-detail", pk=volunteer.pk)


class VolunteerReinstateView(LoginRequiredMixin, View):
    """
    POST-only: return a volunteer to the active roster.

    Clears de-roster audit fields so the UI no longer shows "De-rostered";
    historical fact of a past de-roster is not retained on the row (use Django
    admin history / backups if a permanent audit trail is required).
    """

    http_method_names = ["post"]

    def post(self, request, *args, **kwargs):
        volunteer = get_object_or_404(
            Volunteer.objects.select_related("unit"), pk=kwargs["pk"]
        )
        if not can_deroster_volunteer(request.user, volunteer):
            raise PermissionDenied
        if volunteer.is_active:
            messages.info(request, "This volunteer is already on the active roster.")
            return redirect("personnel:volunteer-detail", pk=volunteer.pk)

        volunteer.is_active = True
        volunteer.derostered_on = None
        volunteer.deroster_reason = ""
        volunteer.save()
        messages.success(
            request,
            f"{volunteer.name} has been reinstated to the active roster.",
        )
        return redirect("personnel:volunteer-detail", pk=volunteer.pk)


class VolunteerCreateView(LoginRequiredMixin, UserPassesTestMixin, CreateView):
    """
    Create a new volunteer roster row from the app (not Django admin).

    Admin / statewide UIC may post to any unit. A regular UIC is pinned to
    ``user.unit`` by VolunteerForm. New rows start ``is_active=True``.
    """

    model = Volunteer
    form_class = VolunteerForm
    template_name = "personnel/volunteer_form.html"

    def test_func(self) -> bool:
        return can_manage_volunteer_roster(self.request.user)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        # Pass the operator so the unit queryset cannot include foreign units.
        kwargs["user"] = self.request.user
        return kwargs

    def get_initial(self):
        """
        Pre-select unit: UIC → their unit; Admin may pass ``?unit=<pk>``.
        """
        initial = super().get_initial()
        user = self.request.user
        if not is_volunteer_selection_admin(user) and getattr(user, "unit", None):
            initial["unit"] = user.unit
            return initial
        # Admin / CCDTI: optional deep-link from a unit detail page.
        unit_pk = self.request.GET.get("unit", "").strip()
        if unit_pk.isdigit():
            initial["unit"] = unit_pk
        return initial

    def form_valid(self, form):
        messages.success(
            self.request,
            f"Volunteer “{form.instance.name}” added to {form.instance.unit.name}.",
        )
        return super().form_valid(form)

    def get_success_url(self):
        return reverse("personnel:volunteer-detail", kwargs={"pk": self.object.pk})

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["is_create"] = True
        return context


class VolunteerUpdateView(LoginRequiredMixin, UserPassesTestMixin, UpdateView):
    """
    Edit an existing volunteer that falls inside the operator's unit scope.

    Inactive / de-rostered rows remain editable so contact details can be
    corrected without reinstating them first.
    """

    model = Volunteer
    form_class = VolunteerForm
    template_name = "personnel/volunteer_form.html"
    context_object_name = "volunteer"

    def test_func(self) -> bool:
        return can_manage_volunteer_roster(self.request.user)

    def get_queryset(self):
        # Scoped queryset → forged PK for another unit is HTTP 404, not 200.
        return volunteers_manageable_queryset(self.request.user)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["user"] = self.request.user
        return kwargs

    def form_valid(self, form):
        messages.success(
            self.request,
            f"Volunteer “{form.instance.name}” updated.",
        )
        return super().form_valid(form)

    def get_success_url(self):
        return reverse("personnel:volunteer-detail", kwargs={"pk": self.object.pk})

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["is_create"] = False
        return context


# ─────────────────────────────────────────────────────────────────────────────
# OFFICE DUTY — MONTHLY CSV (template download, upload, admin status, email UIC)
# ─────────────────────────────────────────────────────────────────────────────


class OfficeDutyMonthlyHubView(LoginRequiredMixin, UserPassesTestMixin, TemplateView):
    """
    Landing page: download blank CSV (GET to separate URL) and upload filled CSV.

    UICs work only for their unit; Admins pick any unit.
    """

    template_name = "personnel/office_duty_monthly.html"

    def test_func(self) -> bool:
        return can_access_office_duty_csv_workflow(self.request.user)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        today = timezone.localdate()
        initial = {"year": today.year, "month": today.month}
        if getattr(self.request.user, "unit_id", None):
            initial["unit"] = self.request.user.unit
        context["download_form"] = OfficeDutyMonthlySelectorForm(
            initial=initial,
            user=self.request.user,
            prefix="dl",
        )
        context["upload_form"] = OfficeDutyMonthlyUploadForm(
            initial=initial,
            user=self.request.user,
            prefix="up",
        )
        context["is_personnel_admin"] = is_personnel_admin(self.request.user)
        return context


class OfficeDutyMonthlyTemplateDownloadView(
    LoginRequiredMixin, UserPassesTestMixin, View
):
    """GET: validated unit/year/month → CSV attachment."""

    def test_func(self) -> bool:
        return can_access_office_duty_csv_workflow(self.request.user)

    def get(self, request, *args, **kwargs):
        form = OfficeDutyMonthlySelectorForm(
            request.GET, user=request.user, prefix="dl"
        )
        if not form.is_valid():
            return HttpResponseBadRequest("Invalid or incomplete parameters.")
        unit = form.cleaned_data["unit"]
        if not can_create_office_duty(request.user, unit):
            raise PermissionDenied
        year = form.cleaned_data["year"]
        month = form.cleaned_data["month"]
        body = build_office_duty_template_csv_bytes(unit, year, month)
        filename = f"office-duty_{unit.slug}_{year}_{month:02d}.csv"
        response = HttpResponse(body, content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        return response


class OfficeDutyMonthlyUploadView(LoginRequiredMixin, UserPassesTestMixin, View):
    """
    POST: multipart CSV → upsert monthly rows + submission record.

    There is no separate office-duty update/delete UI; re-upload upserts the
    same (volunteer, year, month) rows. Authorization is create-only and
    unit-scoped for UICs.
    """

    http_method_names = ["post"]

    def test_func(self) -> bool:
        return can_access_office_duty_csv_workflow(self.request.user)

    def post(self, request, *args, **kwargs):
        form = OfficeDutyMonthlyUploadForm(
            request.POST,
            request.FILES,
            user=request.user,
            prefix="up",
        )
        if not form.is_valid():
            for _field, errs in form.errors.items():
                for err in errs:
                    messages.error(request, err)
            return redirect("personnel:office-duty-monthly")
        unit = form.cleaned_data["unit"]
        if not can_create_office_duty(request.user, unit):
            raise PermissionDenied
        year = form.cleaned_data["year"]
        month = form.cleaned_data["month"]
        upload = form.cleaned_data["csv_file"]
        try:
            raw = upload.read()
            count = apply_office_duty_csv_upload(
                raw,
                unit,
                year,
                month,
                request.user,
            )
        except DjangoValidationError as exc:
            err_dict = getattr(exc, "message_dict", None)
            if isinstance(err_dict, dict):
                for parts in err_dict.values():
                    for part in parts:
                        messages.error(request, part)
            else:
                for part in exc.messages:
                    messages.error(request, part)
            return redirect("personnel:office-duty-monthly")
        messages.success(
            request,
            f"Imported monthly duty for {count} volunteer(s) — {unit.name} {year}-{month:02d}.",
        )
        return redirect("personnel:office-duty-monthly")


class OfficeDutyMonthlyStatusView(
    LoginRequiredMixin, UserPassesTestMixin, TemplateView
):
    """
    Admin-only matrix: each unit shows whether a submission exists for the
    selected calendar month, plus optional email-template action for one unit.
    """

    template_name = "personnel/office_duty_status.html"

    def test_func(self) -> bool:
        return is_personnel_admin(self.request.user)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        today = timezone.localdate()
        filt = OfficeDutyMonthlyStatusFilterForm(
            self.request.GET or None,
            initial={"year": today.year, "month": today.month},
            prefix="st",
        )
        year, month = today.year, today.month
        if filt.is_valid():
            year = filt.cleaned_data["year"]
            month = filt.cleaned_data["month"]
        subs = {
            s.unit_id: s
            for s in OfficeDutyMonthSubmission.objects.filter(
                year=year,
                month=month,
            ).select_related("unit", "submitted_by")
        }
        rows = []
        for unit in Unit.objects.order_by("name"):
            sub = subs.get(unit.pk)
            rows.append(
                {
                    "unit": unit,
                    "submission": sub,
                    "submitted": sub is not None,
                },
            )
        context["filter_form"] = filt
        context["status_year"] = year
        context["status_month"] = month
        context["unit_rows"] = rows
        context["email_form"] = OfficeDutyEmailUICForm(
            initial={"year": year, "month": month},
            prefix="em",
        )
        return context


class OfficeDutyEmailTemplateToUICView(LoginRequiredMixin, UserPassesTestMixin, View):
    """
    POST: build the same blank CSV as download and email each UIC for the unit.

    If there is no UIC or no usable email, do not send mail (choice B): message
    + admin must download the template and contact the UIC manually.
    """

    http_method_names = ["post"]

    def test_func(self) -> bool:
        return is_personnel_admin(self.request.user)

    def post(self, request, *args, **kwargs):
        form = OfficeDutyEmailUICForm(request.POST, prefix="em")
        if not form.is_valid():
            for _f, errs in form.errors.items():
                for err in errs:
                    messages.error(request, err)
            return redirect("personnel:office-duty-status")

        unit = form.cleaned_data["unit"]
        year = form.cleaned_data["year"]
        month = form.cleaned_data["month"]
        uics = list(
            User.objects.filter(
                role=UserRole.UNIT_IN_CHARGE,
                unit_id=unit.pk,
                is_active=True,
            ),
        )
        attachment = build_office_duty_template_csv_bytes(unit, year, month)
        filename = f"office-duty_{unit.slug}_{year}_{month:02d}.csv"

        if not uics:
            messages.warning(
                request,
                "No active Unit In-Charge user is linked to this unit. "
                "Download the template below and contact the UIC manually.",
            )
            return redirect(
                f"{reverse('personnel:office-duty-status')}?st-year={year}&st-month={month}"
            )

        recipients = [u for u in uics if (u.email or "").strip()]
        if not recipients:
            messages.warning(
                request,
                "No UIC email address on file. Download the template and contact the UIC manually.",
            )
            return redirect(
                f"{reverse('personnel:office-duty-status')}?st-year={year}&st-month={month}"
            )

        subject = (
            f"[Civil Defence] Office duty CSV template — {unit.name} {year}-{month:02d}"
        )
        body = (
            f"Please fill the attached CSV with days worked in office for {year}-{month:02d} "
            f"and upload it via Personnel → Office duty (CSV) on the web portal.\n\n"
            f"Unit: {unit.name}\n"
        )
        from_email = (
            getattr(settings, "DEFAULT_FROM_EMAIL", None) or "webmaster@localhost"
        )
        sent = 0
        for u in recipients:
            msg = EmailMessage(subject, body, from_email, [u.email.strip()])
            msg.attach(filename, attachment, "text/csv")
            msg.send(fail_silently=False)
            sent += 1
        messages.success(request, f"Sent template by email to {sent} UIC recipient(s).")
        return redirect(
            f"{reverse('personnel:office-duty-status')}?st-year={year}&st-month={month}"
        )


# ─────────────────────────────────────────────────────────────────────────────
# VOLUNTEER AUTOCOMPLETE SEARCH (shared by Incident / Training / Bandobust)
# ─────────────────────────────────────────────────────────────────────────────


class VolunteerSearchView(LoginRequiredMixin, UserPassesTestMixin, View):
    """
    JSON helper for jQuery UI Autocomplete across apps.

    Response shape: ``{"results": [{"id": pk, "label": "..."}, ...]}``.

    Admin searches every active volunteer statewide. UIC searches their
    managed unit tree (own unit + descendants). Anonymous users are redirected
    to login; authenticated users without selection rights get JSON 403.
    """

    def test_func(self) -> bool:
        # Gate on the shared helper so Incident / Training / Bandobust stay aligned.
        return can_search_volunteers_for_selection(self.request.user)

    def handle_no_permission(self):
        # Anonymous → LoginRequiredMixin redirect. Authenticated-but-forbidden →
        # JSON 403 so autocomplete XHR does not follow an HTML login page.
        if not self.request.user.is_authenticated:
            return LoginRequiredMixin.handle_no_permission(self)
        return JsonResponse({"results": [], "detail": "forbidden"}, status=403)

    def get(self, request, *args, **kwargs):
        # ``q`` is the typed prefix from jQuery UI; empty → no DB work.
        results = search_active_volunteers(
            request.user,
            request.GET.get("q", ""),
            unit=getattr(request.user, "unit", None),
        )
        return JsonResponse({"results": results})


class EquipmentSearchView(LoginRequiredMixin, UserPassesTestMixin, View):
    """
    JSON autocomplete for functional equipment (Admin statewide / UIC managed tree).

    Same auth gate as volunteer search so Incident / Bandobust operators can use it.
    """

    def test_func(self) -> bool:
        return can_search_volunteers_for_selection(self.request.user)

    def handle_no_permission(self):
        if not self.request.user.is_authenticated:
            return LoginRequiredMixin.handle_no_permission(self)
        return JsonResponse({"results": [], "detail": "forbidden"}, status=403)

    def get(self, request, *args, **kwargs):
        results = search_functional_equipment(
            request.user,
            request.GET.get("q", ""),
            unit=getattr(request.user, "unit", None),
        )
        return JsonResponse({"results": results})


class VehicleSearchView(LoginRequiredMixin, UserPassesTestMixin, View):
    """
    JSON autocomplete for available vehicles (Admin statewide / UIC managed tree).
    """

    def test_func(self) -> bool:
        return can_search_volunteers_for_selection(self.request.user)

    def handle_no_permission(self):
        if not self.request.user.is_authenticated:
            return LoginRequiredMixin.handle_no_permission(self)
        return JsonResponse({"results": [], "detail": "forbidden"}, status=403)

    def get(self, request, *args, **kwargs):
        results = search_available_vehicles(
            request.user,
            request.GET.get("q", ""),
            unit=getattr(request.user, "unit", None),
        )
        return JsonResponse({"results": results})


# ─────────────────────────────────────────────────────────────────────────────
# SOI LIST / DETAIL / CREATE / UPDATE + AUTOCOMPLETE SEARCH
# ─────────────────────────────────────────────────────────────────────────────


def _can_manage_sois(user) -> bool:
    """
    Return whether ``user`` may create or edit SOI roster rows.

    Admin (application role or superuser) may manage any SOI. UIC needs an
    assigned unit so create/update can scope the unit dropdown to the tree.
    """
    if is_volunteer_selection_admin(user):
        return True
    return bool(
        getattr(user, "is_authenticated", False)
        and getattr(user, "is_unit_in_charge", False)
        and getattr(user, "unit_id", None) is not None,
    )


def _sois_visible_queryset(user):
    """
    SOIs the user may see on list/detail pages.

    Same pool as selection (Admin statewide / UIC managed tree).
    """
    return active_sois_queryset(user)


class SoiListView(LoginRequiredMixin, ListView):
    """
    Paginated, searchable table of active SOIs in the caller's scope.

    Supported GET parameters:
      ?q=<name>      — case-insensitive name search
      ?unit=<id>     — filter to a specific unit (still within scope)
      ?gender=<M|F>  — filter by gender
    """

    model = Soi
    template_name = "personnel/soi_list.html"
    context_object_name = "sois"
    paginate_by = 50

    def get_queryset(self):
        # Scope first so UIC never sees foreign-unit SOIs even via ?unit=.
        qs = _sois_visible_queryset(self.request.user).order_by(
            "unit__name",
            "name",
        )

        self.q = self.request.GET.get("q", "").strip()
        self.unit_id = self.request.GET.get("unit", "").strip()
        self.gender = self.request.GET.get("gender", "").strip()

        if self.q:
            qs = qs.filter(name__icontains=self.q)
        if self.unit_id:
            qs = qs.filter(unit_id=self.unit_id)
        if self.gender:
            qs = qs.filter(gender=self.gender)

        return qs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["q"] = self.q
        context["selected_unit"] = self.unit_id
        context["selected_gender"] = self.gender
        # Unit filter dropdown: Admin sees all units; UIC sees managed tree.
        if is_volunteer_selection_admin(self.request.user):
            context["units"] = Unit.objects.order_by("name")
        elif getattr(self.request.user, "unit", None) is not None:
            context["units"] = self.request.user.unit.managed_units()
        else:
            context["units"] = Unit.objects.none()
        context["total_count"] = self.get_queryset().count()
        context["can_manage"] = _can_manage_sois(self.request.user)
        return context


class SoiDetailView(LoginRequiredMixin, DetailView):
    """Full detail card for a single SOI (scoped queryset)."""

    model = Soi
    template_name = "personnel/soi_detail.html"
    context_object_name = "soi"

    def get_queryset(self):
        # Detail uses the same scope as list so a forged PK cannot leak.
        return _sois_visible_queryset(self.request.user)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["can_manage"] = _can_manage_sois(self.request.user)
        return context


class SoiCreateView(LoginRequiredMixin, UserPassesTestMixin, CreateView):
    """
    Create a new SOI roster row.

    Admin may post to any unit; UIC may only choose units in their managed tree
    (enforced by SoiForm).
    """

    model = Soi
    form_class = SoiForm
    template_name = "personnel/soi_form.html"

    def test_func(self) -> bool:
        return _can_manage_sois(self.request.user)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        # Pass the operator into the form so unit queryset is scoped.
        kwargs["user"] = self.request.user
        return kwargs

    def form_valid(self, form):
        messages.success(
            self.request,
            f"SOI “{form.instance.name}” created.",
        )
        return super().form_valid(form)

    def get_success_url(self):
        return reverse("personnel:soi-detail", kwargs={"pk": self.object.pk})

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["is_create"] = True
        return context


class SoiUpdateView(LoginRequiredMixin, UserPassesTestMixin, UpdateView):
    """Edit an existing SOI that falls inside the operator's scope."""

    model = Soi
    form_class = SoiForm
    template_name = "personnel/soi_form.html"
    context_object_name = "soi"

    def test_func(self) -> bool:
        return _can_manage_sois(self.request.user)

    def get_queryset(self):
        return _sois_visible_queryset(self.request.user)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["user"] = self.request.user
        return kwargs

    def form_valid(self, form):
        messages.success(
            self.request,
            f"SOI “{form.instance.name}” updated.",
        )
        return super().form_valid(form)

    def get_success_url(self):
        return reverse("personnel:soi-detail", kwargs={"pk": self.object.pk})

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["is_create"] = False
        return context


class SoiSearchView(LoginRequiredMixin, UserPassesTestMixin, View):
    """
    JSON helper for jQuery UI Autocomplete (incident dispatch, training enrol).

    Response shape: ``{"results": [{"id": pk, "label": "..."}, ...]}``.
    Same Admin / UIC gate as volunteer search.
    """

    def test_func(self) -> bool:
        return can_search_sois_for_selection(self.request.user)

    def handle_no_permission(self):
        if not self.request.user.is_authenticated:
            return LoginRequiredMixin.handle_no_permission(self)
        return JsonResponse({"results": [], "detail": "forbidden"}, status=403)

    def get(self, request, *args, **kwargs):
        results = search_active_sois(
            request.user,
            request.GET.get("q", ""),
            unit=getattr(request.user, "unit", None),
        )
        return JsonResponse({"results": results})
