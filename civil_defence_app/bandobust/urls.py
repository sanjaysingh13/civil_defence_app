"""
Bandobust URL configuration.
Mounted under "bandobust/" with namespace "bandobust".
"""

from django.urls import path

from . import views

app_name = "bandobust"

urlpatterns = [
    path("", views.BandobustListView.as_view(), name="bandobust-list"),
    path("create/", views.BandobustCreateView.as_view(), name="bandobust-create"),
    path("<int:pk>/", views.BandobustDetailView.as_view(), name="bandobust-detail"),
    path("<int:pk>/edit/", views.BandobustEditView.as_view(), name="bandobust-edit"),
    path(
        "<int:pk>/unlock/",
        views.BandobustUnlockView.as_view(),
        name="bandobust-unlock",
    ),
    path(
        "<int:pk>/lock/",
        views.BandobustLockView.as_view(),
        name="bandobust-lock",
    ),
    path(
        "<int:pk>/delete/",
        views.BandobustDeleteView.as_view(),
        name="bandobust-delete",
    ),
]
