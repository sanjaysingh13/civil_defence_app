"""
Units app URL configuration.

Mounted under ``/units/`` in config/urls.py with namespace ``units``.
"""

from django.urls import path

from civil_defence_app.units import views

# app_name is required for namespaced URLs (``units:unit-list``, etc.).
app_name = "units"

urlpatterns = [
    # GET /units/          → list all units
    path("", views.UnitListView.as_view(), name="unit-list"),
    # GET /units/<pk>/     → cross-domain dashboard for one unit
    path("<int:pk>/", views.UnitDetailView.as_view(), name="unit-detail"),
]
