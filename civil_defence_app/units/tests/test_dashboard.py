"""
Tests for units.dashboard aggregation helpers.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.utils import timezone

from civil_defence_app.bandobust.models import BandobustAssignment
from civil_defence_app.bandobust.models import BandobustDuty
from civil_defence_app.equipment.models import EquipmentCategory
from civil_defence_app.incidents.models import IncidentAssignment
from civil_defence_app.incidents.models import IncidentSoiAssignment
from civil_defence_app.incidents.tests.factories import EquipmentFactory
from civil_defence_app.incidents.tests.factories import IncidentFactory
from civil_defence_app.incidents.tests.factories import SoiFactory
from civil_defence_app.incidents.tests.factories import UnitFactory
from civil_defence_app.incidents.tests.factories import VehicleFactory
from civil_defence_app.incidents.tests.factories import VolunteerFactory
from civil_defence_app.training.models import Training
from civil_defence_app.training.models import TrainingAttendance
from civil_defence_app.training.models import TrainingInstance
from civil_defence_app.training.models import TrainingSoiAttendance
from civil_defence_app.training.models import TrainingType
from civil_defence_app.units.dashboard import bandobust_monthly
from civil_defence_app.units.dashboard import build_unit_dashboard
from civil_defence_app.units.dashboard import equipment_by_category
from civil_defence_app.units.dashboard import incidents_monthly
from civil_defence_app.units.dashboard import personnel_summary
from civil_defence_app.units.dashboard import trainings_monthly
from civil_defence_app.units.dashboard import vehicles_summary

pytestmark = pytest.mark.django_db


def test_personnel_summary_counts_active_only():
    unit = UnitFactory.create()
    VolunteerFactory.create(unit=unit, is_active=True, gender="M")
    VolunteerFactory.create(unit=unit, is_active=True, gender="F")
    VolunteerFactory.create(unit=unit, is_active=False, gender="M")
    SoiFactory.create(unit=unit, is_active=True)
    SoiFactory.create(unit=unit, is_active=False)

    summary = personnel_summary(unit)
    assert summary["volunteer_total"] == 2
    assert summary["soi_total"] == 1
    by_code = {g["code"]: g["count"] for g in summary["volunteer_by_gender"]}
    assert by_code["M"] == 1
    assert by_code["F"] == 1


def test_incidents_monthly_counts_and_deployed():
    unit = UnitFactory.create()
    now = timezone.now()
    incident = IncidentFactory.create(unit=unit, start_time=now)
    vol = VolunteerFactory.create(unit=unit)
    soi = SoiFactory.create(unit=unit)
    IncidentAssignment.objects.create(incident=incident, volunteer=vol)
    IncidentSoiAssignment.objects.create(incident=incident, soi=soi)

    # Old incident outside the 12-month window should be ignored.
    IncidentFactory.create(
        unit=unit,
        start_time=now - timedelta(days=400),
    )

    data = incidents_monthly(unit)
    assert len(data["labels"]) == 12
    assert data["total_incidents"] == 1
    assert data["total_deployed"] == 2
    assert sum(data["incident_counts"]) == 1
    assert sum(data["personnel_deployed"]) == 2


def test_equipment_by_category_includes_zeros():
    unit = UnitFactory.create()
    EquipmentFactory.create(unit=unit, category=EquipmentCategory.FIRE)
    EquipmentFactory.create(unit=unit, category=EquipmentCategory.FIRE)

    data = equipment_by_category(unit)
    assert data["total"] == 2
    fire = next(c for c in data["categories"] if c["code"] == EquipmentCategory.FIRE)
    assert fire["count"] == 2
    # Every category appears even when empty.
    assert len(data["categories"]) == len(EquipmentCategory)


def test_trainings_monthly_sums_volunteer_and_soi_attendances():
    unit = UnitFactory.create()
    today = timezone.localdate()
    programme = Training.objects.create(
        name="Basic CD",
        training_type=TrainingType.BASIC,
    )
    instance = TrainingInstance.objects.create(
        training=programme,
        unit=unit,
        start_date=today,
        end_date=today,
    )
    vol = VolunteerFactory.create(unit=unit)
    soi = SoiFactory.create(unit=unit)
    TrainingAttendance.objects.create(
        volunteer=vol,
        training_instance=instance,
    )
    TrainingSoiAttendance.objects.create(
        soi=soi,
        training_instance=instance,
    )

    data = trainings_monthly(unit)
    assert data["total_instances"] == 1
    assert data["total_trainees"] == 2
    assert sum(data["instance_counts"]) == 1
    assert sum(data["trainee_counts"]) == 2


def test_vehicles_summary_totals():
    unit = UnitFactory.create()
    VehicleFactory.create(unit=unit)
    VehicleFactory.create(unit=unit)
    data = vehicles_summary(unit)
    assert data["total"] == 2
    assert sum(data["type_counts"]) == 2


def test_bandobust_monthly_counts_and_deployed():
    unit = UnitFactory.create()
    today = timezone.localdate()
    duty = BandobustDuty.objects.create(
        unit=unit,
        title="Temple duty",
        start_date=today,
        end_date=today,
    )
    vol = VolunteerFactory.create(unit=unit)
    BandobustAssignment.objects.create(bandobust=duty, volunteer=vol)

    data = bandobust_monthly(unit)
    assert data["total_duties"] == 1
    assert data["total_deployed"] == 1


def test_build_unit_dashboard_keys():
    unit = UnitFactory.create()
    dash = build_unit_dashboard(unit)
    assert set(dash.keys()) == {
        "personnel",
        "incidents",
        "equipment",
        "trainings",
        "vehicles",
        "bandobust",
    }
