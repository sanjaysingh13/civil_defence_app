"""Tests for training/models.py — string representations and edge cases."""

from __future__ import annotations

import pytest

from civil_defence_app.incidents.tests.factories import UnitFactory
from civil_defence_app.incidents.tests.factories import VolunteerFactory
from civil_defence_app.training.models import Training
from civil_defence_app.training.models import TrainingAttendance
from civil_defence_app.training.models import TrainingInstance
from civil_defence_app.training.models import TrainingType
from civil_defence_app.training.tests.factories import TrainingFactory
from civil_defence_app.training.tests.factories import TrainingInstanceFactory

pytestmark = pytest.mark.django_db


def test_training_str_includes_type_display():
    t = Training.objects.create(
        name="Basic Course",
        training_type=TrainingType.BASIC,
    )
    assert "Basic Course" in str(t)
    assert "Basic" in str(t) or "Foundation" in str(t)


def test_training_instance_str_undated_and_unknown_venue():
    tr = TrainingFactory.create(name="Prog A")
    inst = TrainingInstance.objects.create(
        training=tr,
        unit=None,
        location="",
        start_date=None,
    )
    s = str(inst)
    assert "Prog A" in s
    assert "undated" in s
    assert "Unknown venue" in s


def test_training_instance_str_with_dates():
    from datetime import date

    tr = TrainingFactory.create(name="Prog B")
    unit = UnitFactory.create()
    inst = TrainingInstance.objects.create(
        training=tr,
        unit=unit,
        location="Hall",
        start_date=date(2024, 1, 15),
    )
    assert "Prog B" in str(inst)
    assert "Hall" in str(inst)
    assert "2024" in str(inst)


def test_training_attendance_str():
    tr = TrainingFactory.create()
    unit = UnitFactory.create()
    inst = TrainingInstanceFactory.create(training=tr, unit=unit)
    vol = VolunteerFactory.create(unit=unit, name="Pat Citizen")
    att = TrainingAttendance.objects.create(volunteer=vol, training_instance=inst)
    assert "Pat Citizen" in str(att)
    assert str(inst) in str(att) or "Prog" in str(att)


def test_syllabus_item_str_and_ordering():
    """Syllabus rows store short labels and order by sort_order then pk."""
    from civil_defence_app.training.models import TrainingSyllabusItem

    tr = TrainingFactory.create()
    second = TrainingSyllabusItem.objects.create(
        training=tr,
        sl_no="2",
        subject="Fire Safety",
        period_type="Prac",
        number_of_periods="3",
        sort_order=1,
    )
    first = TrainingSyllabusItem.objects.create(
        training=tr,
        sl_no="1",
        subject="Intro",
        period_type="Theory",
        number_of_periods="1",
        sort_order=0,
    )
    ordered = list(tr.syllabus_items.all())
    assert ordered[0].pk == first.pk
    assert ordered[1].pk == second.pk
    assert "1" in str(first)
    assert "Intro" in str(first)


def test_training_instance_photo_str_and_is_image(settings, tmp_path):
    """Photographs store under the batch and expose is_image for the carousel."""
    from django.core.files.uploadedfile import SimpleUploadedFile

    from civil_defence_app.training.models import TrainingInstancePhoto

    settings.MEDIA_ROOT = tmp_path
    png = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\x0f"
        b"\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    inst = TrainingInstanceFactory.create()
    photo = TrainingInstancePhoto.objects.create(
        training_instance=inst,
        image=SimpleUploadedFile("scene.png", png, content_type="image/png"),
        caption="Opening",
    )
    assert photo.is_image
    assert "Opening" in str(photo)
    assert inst.photos.count() == 1
