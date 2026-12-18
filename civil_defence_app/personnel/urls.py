"""
Personnel app URL configuration.

All URLs defined here are mounted under the "personnel/" prefix in
config/urls.py and share the namespace "personnel".

Legacy ``/personnel/units/`` paths permanently redirect to the ``units`` app.
"""

from django.urls import path
from django.views.generic import RedirectView

from . import views

# app_name is required for namespaced URLs.
# It must match the namespace= kwarg used in config/urls.py.
app_name = "personnel"

urlpatterns = [
    # Compat redirects: old /personnel/units/ → /units/
    path(
        "units/",
        RedirectView.as_view(pattern_name="units:unit-list", permanent=True),
        name="unit-list-redirect",
    ),
    path(
        "units/<int:pk>/",
        RedirectView.as_view(pattern_name="units:unit-detail", permanent=True),
        name="unit-detail-redirect",
    ),
    # ── Volunteers ────────────────────────────────────────────────────────────
    # GET /personnel/volunteers/       → paginated list with search/filter
    path("volunteers/", views.VolunteerListView.as_view(), name="volunteer-list"),
    # GET/POST /personnel/volunteers/new/ → app-based create (Admin any unit, UIC own)
    path(
        "volunteers/new/",
        views.VolunteerCreateView.as_view(),
        name="volunteer-create",
    ),
    # GET /personnel/api/volunteers/search/ → shared autocomplete JSON
    # Must stay before volunteers/<pk>/ so "api" is never treated as a PK.
    path(
        "api/volunteers/search/",
        views.VolunteerSearchView.as_view(),
        name="volunteer-search",
    ),
    path(
        "api/equipment/search/",
        views.EquipmentSearchView.as_view(),
        name="equipment-search",
    ),
    path(
        "api/vehicles/search/",
        views.VehicleSearchView.as_view(),
        name="vehicle-search",
    ),
    path(
        "api/sois/search/",
        views.SoiSearchView.as_view(),
        name="soi-search",
    ),
    # GET /personnel/volunteers/<pk>/  → detail of one volunteer
    path(
        "volunteers/<int:pk>/",
        views.VolunteerDetailView.as_view(),
        name="volunteer-detail",
    ),
    # GET/POST /personnel/volunteers/<pk>/edit/ → app-based update (scoped)
    path(
        "volunteers/<int:pk>/edit/",
        views.VolunteerUpdateView.as_view(),
        name="volunteer-update",
    ),
    path(
        "volunteers/<int:pk>/deroster/",
        views.VolunteerDeRosterView.as_view(),
        name="volunteer-deroster",
    ),
    path(
        "volunteers/<int:pk>/reinstate/",
        views.VolunteerReinstateView.as_view(),
        name="volunteer-reinstate",
    ),
    # ── SOIs (Staff-officer Cum Instructor) ───────────────────────────────────
    path("sois/", views.SoiListView.as_view(), name="soi-list"),
    path("sois/new/", views.SoiCreateView.as_view(), name="soi-create"),
    path("sois/<int:pk>/", views.SoiDetailView.as_view(), name="soi-detail"),
    path("sois/<int:pk>/edit/", views.SoiUpdateView.as_view(), name="soi-update"),
    # Monthly office duty CSV (Admin + UIC with unit)
    path(
        "office-duty/",
        views.OfficeDutyMonthlyHubView.as_view(),
        name="office-duty-monthly",
    ),
    path(
        "office-duty/template/",
        views.OfficeDutyMonthlyTemplateDownloadView.as_view(),
        name="office-duty-template-download",
    ),
    path(
        "office-duty/upload/",
        views.OfficeDutyMonthlyUploadView.as_view(),
        name="office-duty-upload",
    ),
    path(
        "office-duty/status/",
        views.OfficeDutyMonthlyStatusView.as_view(),
        name="office-duty-status",
    ),
    path(
        "office-duty/email-uic/",
        views.OfficeDutyEmailTemplateToUICView.as_view(),
        name="office-duty-email-uic",
    ),
]
