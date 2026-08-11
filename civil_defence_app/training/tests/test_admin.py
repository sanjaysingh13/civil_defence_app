"""Smoke tests for training ModelAdmin callables."""

from __future__ import annotations

import pytest
from django.contrib.admin.sites import AdminSite
from django.contrib.auth import get_user_model
from django.test import RequestFactory

from civil_defence_app.incidents.tests.factories import VolunteerFactory
from civil_defence_app.training.admin import ATTENDANCE_INLINE_MAX
from civil_defence_app.training.admin import TrainingAdmin
from civil_defence_app.training.admin import TrainingAttendanceAdmin
from civil_defence_app.training.admin import TrainingInstanceAdmin
from civil_defence_app.training.models import Training
from civil_defence_app.training.models import TrainingAttendance
from civil_defence_app.training.models import TrainingInstance
from civil_defence_app.training.tests.factories import TrainingFactory
from civil_defence_app.training.tests.factories import TrainingInstanceFactory

pytestmark = pytest.mark.django_db


def _admin_request(method="get", path="/admin/"):
    request = getattr(RequestFactory(), method)(path)
    request.user = get_user_model().objects.create_superuser(
        username="admin",
        email="admin@example.com",
        password="password",
    )
    return request


def test_training_admin_instance_count():
    """list_display helper counts related TrainingInstance rows."""
    training = TrainingFactory.create()
    TrainingInstanceFactory.create(training=training)
    TrainingInstanceFactory.create(training=training)
    ma = TrainingAdmin(Training, AdminSite())
    assert ma.instance_count(training) == 2


def test_training_admin_mutate_permissions_admin_only():
    """
    Catalogue programmes: only application Admin / superuser may add/change/delete.

    Matches the website TrainingProgrammeCreateView / UpdateView gate so a
    staff UIC with model perms cannot redefine programmes via /admin/.
    """
    from civil_defence_app.incidents.tests.factories import AdminUserFactory
    from civil_defence_app.incidents.tests.factories import UICUserFactory
    from civil_defence_app.users.models import UserRole

    ma = TrainingAdmin(Training, AdminSite())
    rf = RequestFactory()

    # Application Admin (staff) — full mutate access.
    admin_req = rf.get("/admin/")
    admin_req.user = AdminUserFactory.create()
    assert ma.has_add_permission(admin_req) is True
    assert ma.has_change_permission(admin_req) is True
    assert ma.has_delete_permission(admin_req) is True
    assert ma.has_view_permission(admin_req) is True

    # UIC who is also Django staff — may view (autocomplete) but not mutate.
    uic_req = rf.get("/admin/")
    uic = UICUserFactory.create()
    uic.is_staff = True
    uic.save(update_fields=["is_staff"])
    uic_req.user = uic
    assert ma.has_add_permission(uic_req) is False
    assert ma.has_change_permission(uic_req) is False
    assert ma.has_delete_permission(uic_req) is False
    assert ma.has_view_permission(uic_req) is True

    # Plain volunteer staff account — same: view yes, mutate no.
    vol_req = rf.get("/admin/")
    vol_req.user = get_user_model().objects.create_user(
        username="vol_staff",
        password="password",
        is_staff=True,
        role=UserRole.VOLUNTEER,
    )
    assert ma.has_add_permission(vol_req) is False
    assert ma.has_change_permission(vol_req) is False
    assert ma.has_view_permission(vol_req) is True


def test_training_instance_admin_hides_inline_for_large_batches():
    """Large attendance lists drop the attendance inline but keep photographs."""
    instance = TrainingInstanceFactory.create()
    request = _admin_request()
    admin_obj = TrainingInstanceAdmin(TrainingInstance, AdminSite())

    for _ in range(ATTENDANCE_INLINE_MAX):
        TrainingAttendance.objects.create(
            volunteer=VolunteerFactory.create(),
            training_instance=instance,
        )

    inlines = admin_obj.get_inline_instances(request, instance)
    assert len(inlines) == 1
    assert inlines[0].__class__.__name__ == "TrainingInstancePhotoInline"

    links = admin_obj.attendance_admin_links(instance)
    assert "View 150 attendees" in links
    assert "Add attendee" in links
    assert f"training_instance__id__exact={instance.pk}" in links
    assert f"training_instance={instance.pk}" in links


def test_training_instance_admin_keeps_inline_for_small_batches():
    instance = TrainingInstanceFactory.create()
    request = _admin_request()
    admin_obj = TrainingInstanceAdmin(TrainingInstance, AdminSite())

    TrainingAttendance.objects.create(
        volunteer=VolunteerFactory.create(),
        training_instance=instance,
    )

    # Photo inline + attendance inline.
    assert len(admin_obj.get_inline_instances(request, instance)) == 2
    assert "attendance_admin_links" not in admin_obj.get_readonly_fields(
        request, instance
    )


def test_training_attendance_admin_prefills_training_instance():
    instance = TrainingInstanceFactory.create()
    request = RequestFactory().get(
        f"/admin/training/trainingattendance/add/?training_instance={instance.pk}"
    )
    admin_obj = TrainingAttendanceAdmin(TrainingAttendance, AdminSite())

    assert admin_obj.get_changeform_initial_data(request) == {
        "training_instance": str(instance.pk),
    }
