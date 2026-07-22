"""Authorization matrix tests for office-duty CSV create."""

import pytest
from django.contrib.auth.models import AnonymousUser

from civil_defence_app.incidents.tests.factories import AdminUserFactory
from civil_defence_app.incidents.tests.factories import UICUserFactory
from civil_defence_app.incidents.tests.factories import UnitFactory
from civil_defence_app.personnel.permissions import can_access_office_duty_csv_workflow
from civil_defence_app.personnel.permissions import can_create_office_duty
from civil_defence_app.personnel.permissions import is_personnel_admin
from civil_defence_app.users.models import UserRole

pytestmark = pytest.mark.django_db


def test_admin_role_can_create_office_duty_for_any_unit():
    admin = AdminUserFactory.create(is_superuser=False)
    unit_a = UnitFactory.create()
    unit_b = UnitFactory.create()

    assert is_personnel_admin(admin) is True
    assert can_access_office_duty_csv_workflow(admin) is True
    assert can_create_office_duty(admin, unit_a) is True
    assert can_create_office_duty(admin, unit_b) is True


def test_uic_can_create_office_duty_only_for_own_unit():
    uic = UICUserFactory.create()
    other_unit = UnitFactory.create()

    assert can_access_office_duty_csv_workflow(uic) is True
    assert can_create_office_duty(uic, uic.unit) is True
    assert can_create_office_duty(uic, other_unit) is False


def test_volunteer_and_superuser_without_admin_role_cannot_create_office_duty():
    unit = UnitFactory.create()
    volunteer = UICUserFactory.create(
        role=UserRole.VOLUNTEER,
        unit=unit,
        is_superuser=True,
    )

    assert is_personnel_admin(volunteer) is False
    assert can_access_office_duty_csv_workflow(volunteer) is False
    assert can_create_office_duty(volunteer, unit) is False
    assert can_create_office_duty(AnonymousUser(), unit) is False
