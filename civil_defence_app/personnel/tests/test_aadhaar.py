"""Tests for Aadhaar normalisation and the 12-digit model constraint."""

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from civil_defence_app.incidents.tests.factories import UnitFactory
from civil_defence_app.personnel.models import Volunteer, normalize_aadhaar


# ─────────────────────────────────────────────────────────────────────────────
# HELPER TESTS (pure functions — no DB needed)
# ─────────────────────────────────────────────────────────────────────────────


def test_normalize_aadhaar_strips_spaces_when_exactly_twelve_digits():
    """
    Spaced UIDAI-style values must compress to a continuous 12-digit string.

    ``normalize_aadhaar`` is what imports and the data migration share so that
    "4522 1011 5273" and "452210115273" are treated as the same ID.
    """
    assert normalize_aadhaar("4522 1011 5273") == "452210115273"
    assert normalize_aadhaar("452210115273") == "452210115273"


def test_normalize_aadhaar_rejects_wrong_digit_counts():
    """
    Truncating longer numbers (or padding shorter ones) would invent fake IDs.

    Anything that does not compress to exactly 12 digits becomes "" so callers
    can clear the field instead of storing garbage.
    """
    assert normalize_aadhaar("22857 9902 1620") == ""  # 13 digits
    assert normalize_aadhaar("97579586837") == ""  # 11 digits
    assert normalize_aadhaar("Not Found") == ""
    assert normalize_aadhaar(None) == ""
    assert normalize_aadhaar("") == ""


# ─────────────────────────────────────────────────────────────────────────────
# MODEL / DB CONSTRAINT TESTS
# ─────────────────────────────────────────────────────────────────────────────


@pytest.mark.django_db
def test_volunteer_full_clean_accepts_blank_or_twelve_digits():
    """
    blank=True stays allowed; a clean 12-digit string must pass validators.

    ``full_clean()`` is what ModelForms and admin call — RegexValidator runs
    here (Django skips it for empty CharFields).
    """
    unit = UnitFactory.create(name="Aadhaar Valid Unit")
    blank = Volunteer(unit=unit, serial_no="A1", name="Blank Aadhaar", aadhar_no="")
    blank.full_clean()

    ok = Volunteer(
        unit=unit,
        serial_no="A2",
        name="Ok Aadhaar",
        aadhar_no="452210115273",
    )
    ok.full_clean()


@pytest.mark.django_db
def test_volunteer_full_clean_rejects_spaced_or_short_aadhaar():
    """
    Spaced or short values must fail at the Python validator layer.

    After migration, spaced values should already be compressed; this guards
    new writes that forget to call ``normalize_aadhaar`` first.
    """
    unit = UnitFactory.create(name="Aadhaar Reject Unit")
    spaced = Volunteer(
        unit=unit,
        serial_no="B1",
        name="Spaced",
        aadhar_no="4522 1011 5273",
    )
    with pytest.raises(ValidationError) as exc_info:
        spaced.full_clean()
    assert "aadhar_no" in exc_info.value.message_dict

    short = Volunteer(
        unit=unit,
        serial_no="B2",
        name="Short",
        aadhar_no="12345",
    )
    with pytest.raises(ValidationError):
        short.full_clean()


@pytest.mark.django_db
def test_volunteer_db_check_rejects_non_twelve_digit_aadhaar():
    """
    The CHECK constraint must fire even when validators are bypassed.

    Use an 11-digit string so it fits ``max_length=12`` (PostgreSQL would
    reject a longer varchar before the CHECK runs).  ``save()`` without
    ``full_clean`` skips RegexValidator; IntegrityError proves the DB still
    enforces the rule.
    """
    unit = UnitFactory.create(name="Aadhaar Check Unit")
    with pytest.raises(IntegrityError), transaction.atomic():
        Volunteer.objects.create(
            unit=unit,
            serial_no="C1",
            name="Bad Check",
            aadhar_no="12345678901",
        )
