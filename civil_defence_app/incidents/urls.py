"""
Incidents app URL configuration.
Mounted under "incident/" prefix with namespace "incidents".

URL patterns:
  /incident/                    → incident-list   — paginated table of all incidents
  /incident/dispatch/           → incident-dispatch — log new incident + dispatch resources
  /incident/showcase/           → showcase-latest — public featured Showcase (no login)
  /incident/showcase/<pk>/      → showcase-detail — public Showcase by id (no login)
  /incident/<pk>/               → incident-detail — full detail card for one incident
  /incident/<pk>/edit/          → incident-edit   — update open incident + add resources
  /incident/<pk>/report/        → incident-report — file post-incident report + upload media
"""

from django.urls import path

from . import views

app_name = "incidents"

urlpatterns = [
    # ── List all incidents ────────────────────────────────────────────────────
    # GET /incident/
    path(
        "",
        views.IncidentListView.as_view(),
        name="incident-list",
    ),

    # ── Unit In-Charge: log new incident and dispatch resources ───────────────
    # GET  /incident/dispatch/ → blank dispatch form
    # POST /incident/dispatch/ → create incident + assignments + equipment + vehicles
    # Note: "dispatch/" is defined BEFORE "<int:pk>/" so Django's URL resolver
    # doesn't try to match the string "dispatch" as an integer pk.
    path(
        "dispatch/",
        views.IncidentDispatchView.as_view(),
        name="incident-dispatch",
    ),

    # ── Public Showcase (no login) — must stay before "<int:pk>/" ─────────────
    # GET /incident/showcase/ → newest published Showcase (or empty state)
    path(
        "showcase/",
        views.ShowcaseLatestView.as_view(),
        name="showcase-latest",
    ),
    # GET /incident/showcase/<pk>/ → one published Showcase + older/newer arrows
    path(
        "showcase/<int:pk>/",
        views.ShowcaseDetailView.as_view(),
        name="showcase-detail",
    ),

    # ── Full detail of a single incident ─────────────────────────────────────
    # GET /incident/<pk>/
    path(
        "<int:pk>/",
        views.IncidentDetailView.as_view(),
        name="incident-detail",
    ),

    # ── Unit In-Charge: edit open incident + dispatch additional resources ───
    # GET  /incident/<pk>/edit/ → edit form pre-filled with incident data
    # POST /incident/<pk>/edit/ → save changes + append new assignments/allocs
    path(
        "<int:pk>/edit/",
        views.IncidentEditView.as_view(),
        name="incident-edit",
    ),

    # ── Unit In-Charge: file post-incident report + attach media ──────────────
    # GET  /incident/<pk>/report/ → report form pre-filled with incident data
    # POST /incident/<pk>/report/ → save report text OR upload media files
    path(
        "<int:pk>/report/",
        views.IncidentReportView.as_view(),
        name="incident-report",
    ),
    # Main incident deletion always requires a confirmation GET followed by a
    # CSRF-protected POST. Authorization is enforced again inside the view.
    path(
        "<int:pk>/delete/",
        views.IncidentDeleteView.as_view(),
        name="incident-delete",
    ),
    # Diary entries are created under a parent incident, then addressed by
    # their own primary key for later edits and deletions.
    path(
        "<int:incident_pk>/logs/add/",
        views.IncidentLogCreateView.as_view(),
        name="incident-log-add",
    ),
    path(
        "logs/<int:pk>/edit/",
        views.IncidentLogUpdateView.as_view(),
        name="incident-log-edit",
    ),
    path(
        "logs/<int:pk>/delete/",
        views.IncidentLogDeleteView.as_view(),
        name="incident-log-delete",
    ),
    # Superuser-only: remove one dispatched volunteer via inline POST from detail.
    # Defined outside "<int:pk>/" so assignment pks never collide with incident pks.
    path(
        "assignments/<int:pk>/delete/",
        views.IncidentAssignmentDeleteView.as_view(),
        name="incident-assignment-delete",
    ),
    path(
        "assignments/<int:pk>/periods/add/",
        views.IncidentAssignmentPeriodCreateView.as_view(),
        name="incident-assignment-period-add",
    ),
    path(
        "assignments/<int:pk>/basis/",
        views.IncidentAssignmentBasisUpdateView.as_view(),
        name="incident-assignment-basis",
    ),
    path(
        "assignment-periods/<int:pk>/edit/",
        views.IncidentAssignmentPeriodUpdateView.as_view(),
        name="incident-assignment-period-edit",
    ),
    path(
        "assignment-periods/<int:pk>/delete/",
        views.IncidentAssignmentPeriodDeleteView.as_view(),
        name="incident-assignment-period-delete",
    ),
]
