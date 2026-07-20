"""
Tests for MHA nominal roll CSV export.
"""

from __future__ import annotations

import csv
from pathlib import Path

import pytest
from django.core.management import call_command

from civil_defence_app.incidents.tests.factories import UnitFactory
from civil_defence_app.incidents.tests.factories import VolunteerFactory
from civil_defence_app.personnel.mha_nominal_roll import concatenated_trainings
from civil_defence_app.personnel.mha_nominal_roll import volunteer_to_mha_row
from civil_defence_app.training.models import Training
from civil_defence_app.training.models import TrainingAttendance
from civil_defence_app.training.models import TrainingInstance
from civil_defence_app.training.models import TrainingType


@pytest.mark.django_db
def test_concatenated_trainings_sorted_and_deduped() -> None:
    unit = UnitFactory.create()
    vol = VolunteerFactory.create(unit=unit, hrms_id="")
    t1 = Training.objects.create(name="Fire Fighting", training_type=TrainingType.SPECIALIZED)
    t2 = Training.objects.create(name="Aapda Mitra", training_type=TrainingType.ADVANCED)
    inst1 = TrainingInstance.objects.create(training=t1, unit=unit)
    inst2 = TrainingInstance.objects.create(training=t2, unit=unit)
    inst3 = TrainingInstance.objects.create(training=t2, unit=unit, batch_no="dup-batch")
    TrainingAttendance.objects.create(volunteer=vol, training_instance=inst1)
    TrainingAttendance.objects.create(volunteer=vol, training_instance=inst2)
    TrainingAttendance.objects.create(volunteer=vol, training_instance=inst3)

    vol = type(vol).objects.prefetch_related(
        "training_attendances__training_instance__training",
    ).get(pk=vol.pk)

    assert concatenated_trainings(vol) == "Aapda Mitra; Fire Fighting"


@pytest.mark.django_db
def test_volunteer_row_fields() -> None:
    unit = UnitFactory.create(name="NORTH24 PGS")
    vol = VolunteerFactory.create(
        unit=unit,
        name="Test Volunteer",
        serial_no="42",
        hrms_id="W2017999999",
    )
    row = volunteer_to_mha_row(vol)
    assert row["State"] == "West Bengal"
    assert row["District"] == "North 24 Parganas"
    assert row["Name"] == "Test Volunteer"
    assert row["CD Volunteer Registration Number/Form C Number"] == "W2017999999"
    assert row["Type of service"] == "Permanent"


@pytest.mark.django_db
def test_export_command_writes_csv(tmp_path) -> None:
    unit = UnitFactory.create(name="BANKURA")
    vol = VolunteerFactory.create(unit=unit, serial_no="1", hrms_id="", name="Ram Das")
    training = Training.objects.create(name="Warden Service", training_type=TrainingType.SPECIALIZED)
    inst = TrainingInstance.objects.create(training=training, unit=unit)
    TrainingAttendance.objects.create(volunteer=vol, training_instance=inst)

    out = tmp_path / "roll.csv"
    call_command("export_mha_nominal_roll", "--output", str(out))

    with out.open(encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))

    assert len(rows) == 1
    assert rows[0]["Name"] == "Ram Das"
    assert rows[0]["District"] == "Bankura"
    assert rows[0]["Type of service"] == "Volunteer"
    assert rows[0]["Employed/trained in which service amongst the 12 services of CD"] == (
        "Warden Service"
    )
