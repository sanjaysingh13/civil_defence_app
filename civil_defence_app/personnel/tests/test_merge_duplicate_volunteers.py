"""
Tests for duplicate-volunteer detection and merge helpers.

These exercises cover the policies agreed for ``merge_duplicate_volunteers``:

* same Aadhaar → merge
* same name+unit (case-insensitive) with blank/same Aadhaar → merge
* same name+unit with *different* Aadhaars → skip
* keeper = most populated fields
* personal fields: blank ← donor; keeper wins on conflict
* booleans / choice defaults: True / non-default OR
* linked rows reassigned; unique clashes keep keeper's row
* dry-run does not write; ``--apply`` does
"""

from __future__ import annotations

from datetime import date

import pytest
from django.core.management import call_command

from civil_defence_app.incidents.models import IncidentAssignment
from civil_defence_app.incidents.tests.factories import (
    IncidentFactory,
    UnitFactory,
    VolunteerFactory,
)
from civil_defence_app.personnel.merge_volunteers import (
    choose_keeper,
    compute_personal_field_updates,
    find_duplicate_groups,
    population_score,
    run_merge,
)
from civil_defence_app.personnel.models import (
    BloodGroupChoice,
    GenderChoice,
    Volunteer,
    VolunteerOfficeDutyMonth,
)
from civil_defence_app.training.models import (
    Training,
    TrainingAttendance,
    TrainingInstance,
    TrainingType,
)


# ─────────────────────────────────────────────────────────────────────────────
# DETECTION
# ─────────────────────────────────────────────────────────────────────────────


@pytest.mark.django_db
def test_finds_duplicates_by_same_aadhaar_across_units():
    """
    Rule 1: identical non-empty Aadhaar links volunteers even in different units.

    This catches double-registration of the same person under two districts.
    """
    unit_a = UnitFactory.create(name="UNIT A MERGE")
    unit_b = UnitFactory.create(name="UNIT B MERGE")
    aadhaar = "123456789012"
    v1 = VolunteerFactory.create(
        unit=unit_a,
        name="Ram Das",
        aadhar_no=aadhaar,
        serial_no="A1",
    )
    v2 = VolunteerFactory.create(
        unit=unit_b,
        name="Different Name",
        aadhar_no=aadhaar,
        serial_no="B1",
    )
    # Unrelated control row must not join the group.
    VolunteerFactory.create(unit=unit_a, name="Other", aadhar_no="999999999999")

    groups, skipped = find_duplicate_groups()
    assert skipped == 0
    assert len(groups) == 1
    assert {v.pk for v in groups[0]} == {v1.pk, v2.pk}


@pytest.mark.django_db
def test_finds_duplicates_by_name_unit_case_insensitive_blank_aadhaar():
    """
    Rule 2: same unit + same name ignoring case, both Aadhaar blank → merge.
    """
    unit = UnitFactory.create(name="UNIT NAME MERGE")
    v1 = VolunteerFactory.create(
        unit=unit,
        name="Priya Sharma",
        aadhar_no="",
        serial_no="N1",
    )
    v2 = VolunteerFactory.create(
        unit=unit,
        name="priya sharma",
        aadhar_no="",
        serial_no="N2",
    )

    groups, skipped = find_duplicate_groups(
        Volunteer.objects.filter(unit=unit),
    )
    assert skipped == 0
    assert len(groups) == 1
    assert {v.pk for v in groups[0]} == {v1.pk, v2.pk}


@pytest.mark.django_db
def test_skips_name_unit_when_aadhaar_numbers_conflict():
    """
    Rule 4: same name+unit but two different Aadhaars must not be merged.
    """
    unit = UnitFactory.create(name="UNIT CONFLICT")
    VolunteerFactory.create(
        unit=unit,
        name="Same Person Name",
        aadhar_no="111111111111",
        serial_no="C1",
    )
    VolunteerFactory.create(
        unit=unit,
        name="same person name",
        aadhar_no="222222222222",
        serial_no="C2",
    )

    groups, skipped = find_duplicate_groups(
        Volunteer.objects.filter(unit=unit),
    )
    assert skipped == 1
    assert groups == []


@pytest.mark.django_db
def test_name_unit_merges_blank_aadhaar_with_single_filled():
    """
    Compatible Aadhaar: one blank + one filled under the same name+unit merges,
    and the blank row absorbs the Aadhaar onto the keeper during apply.
    """
    unit = UnitFactory.create(name="UNIT BLANK FILL")
    filled = VolunteerFactory.create(
        unit=unit,
        name="Gopal Roy",
        aadhar_no="333333333333",
        serial_no="F1",
        mobile="9000000001",
    )
    blank = VolunteerFactory.create(
        unit=unit,
        name="gopal roy",
        aadhar_no="",
        serial_no="F2",
    )

    result = run_merge(
        queryset=Volunteer.objects.filter(unit=unit),
        apply=True,
    )
    assert len(result.groups) == 1
    keeper = Volunteer.objects.get(pk=result.groups[0].keeper.pk)
    assert Volunteer.objects.filter(unit=unit).count() == 1
    assert keeper.aadhar_no == "333333333333"
    # Keeper is the more populated (filled) row.
    assert keeper.pk == filled.pk
    assert not Volunteer.objects.filter(pk=blank.pk).exists()


# ─────────────────────────────────────────────────────────────────────────────
# KEEPER + PERSONAL FIELDS
# ─────────────────────────────────────────────────────────────────────────────


@pytest.mark.django_db
def test_choose_keeper_prefers_more_populated_then_lower_pk():
    """
    Most populated fields win; equal scores fall back to lowest primary key.
    """
    unit = UnitFactory.create(name="UNIT SCORE")
    sparse = VolunteerFactory.create(
        unit=unit,
        name="Sparse",
        serial_no="S1",
        mobile="",
        email="",
    )
    rich = VolunteerFactory.create(
        unit=unit,
        name="Rich",
        serial_no="S2",
        mobile="9111111111",
        email="rich@example.com",
        dob=date(1990, 1, 1),
        hrms_id="W2017001",
        blood_group=BloodGroupChoice.O_POS,
        gender=GenderChoice.MALE,
        swasthya_sathi=True,
    )
    assert population_score(rich) > population_score(sparse)
    assert choose_keeper([sparse, rich]).pk == rich.pk

    # Tie-break on pk when scores match (two equally empty-ish rows).
    a = VolunteerFactory.create(unit=unit, name="A", serial_no="T1")
    b = VolunteerFactory.create(unit=unit, name="B", serial_no="T2")
    assert population_score(a) == population_score(b)
    assert choose_keeper([b, a]).pk == min(a.pk, b.pk)


@pytest.mark.django_db
def test_personal_field_union_and_keeper_wins_on_conflict():
    """
    Blank keeper fields fill from donor; conflicting non-empty values keep keeper.
    Booleans OR; choice defaults fill from non-default donor.
    """
    unit = UnitFactory.create(name="UNIT FIELDS")
    # Rich enough to be keeper, but missing some fields the donor has.
    keeper = VolunteerFactory.create(
        unit=unit,
        name="Keeper Name",
        serial_no="K1",
        mobile="9000000001",
        email="keeper@example.com",
        aadhar_no="444444444444",
        hrms_id="KEEP1",
        gender=GenderChoice.OTHER,  # empty default — should fill from donor
        blood_group=BloodGroupChoice.UNKNOWN,
        swasthya_sathi=False,
        computer_knowledge=False,
        is_active=False,
    )
    donor = VolunteerFactory.create(
        unit=unit,
        name="Donor Name",
        serial_no="K2",
        mobile="9999999999",  # conflict — keeper wins
        email="",
        aadhar_no="444444444444",
        dob=date(1985, 5, 5),
        gender=GenderChoice.FEMALE,
        blood_group=BloodGroupChoice.A_POS,
        swasthya_sathi=True,
        computer_knowledge=True,
        is_active=True,
        qualification="Graduate",
    )

    changes = compute_personal_field_updates(keeper, [donor])
    # Conflicting non-empty mobile: keeper keeps its own (rule 2c).
    assert "mobile" not in changes
    assert changes["dob"] == (None, date(1985, 5, 5))
    assert changes["gender"] == (GenderChoice.OTHER, GenderChoice.FEMALE)
    assert changes["blood_group"] == (
        BloodGroupChoice.UNKNOWN,
        BloodGroupChoice.A_POS,
    )
    assert changes["swasthya_sathi"] == (False, True)
    assert changes["computer_knowledge"] == (False, True)
    assert changes["is_active"] == (False, True)
    assert changes["qualification"] == ("", "Graduate")
    # Name is always populated on both — keeper wins, no change.
    assert "name" not in changes


# ─────────────────────────────────────────────────────────────────────────────
# LINKED TABLES + APPLY / DRY-RUN
# ─────────────────────────────────────────────────────────────────────────────


@pytest.mark.django_db
def test_apply_reassigns_linked_rows_and_drops_unique_clashes():
    """
    FKs move to the keeper; duplicate unique keys keep the keeper's row.
    """
    unit = UnitFactory.create(name="UNIT LINKED")
    aadhaar = "555555555555"
    keeper = VolunteerFactory.create(
        unit=unit,
        name="Linked Vol",
        aadhar_no=aadhaar,
        serial_no="L1",
        mobile="9111111111",
        email="k@example.com",
    )
    donor = VolunteerFactory.create(
        unit=unit,
        name="linked vol",
        aadhar_no=aadhaar,
        serial_no="L2",
    )

    incident_shared = IncidentFactory.create(unit=unit)
    incident_donor_only = IncidentFactory.create(unit=unit)
    IncidentAssignment.objects.create(incident=incident_shared, volunteer=keeper)
    IncidentAssignment.objects.create(incident=incident_shared, volunteer=donor)
    IncidentAssignment.objects.create(
        incident=incident_donor_only,
        volunteer=donor,
    )

    training = Training.objects.create(
        name="Merge Test Training",
        training_type=TrainingType.BASIC,
    )
    inst_shared = TrainingInstance.objects.create(training=training, unit=unit)
    inst_donor_only = TrainingInstance.objects.create(training=training, unit=unit)
    TrainingAttendance.objects.create(
        volunteer=keeper,
        training_instance=inst_shared,
    )
    TrainingAttendance.objects.create(
        volunteer=donor,
        training_instance=inst_shared,
    )
    TrainingAttendance.objects.create(
        volunteer=donor,
        training_instance=inst_donor_only,
    )

    VolunteerOfficeDutyMonth.objects.create(
        volunteer=keeper,
        year=2026,
        month=1,
        days_worked=5,
    )
    VolunteerOfficeDutyMonth.objects.create(
        volunteer=donor,
        year=2026,
        month=1,
        days_worked=2,
    )
    VolunteerOfficeDutyMonth.objects.create(
        volunteer=donor,
        year=2026,
        month=2,
        days_worked=3,
    )

    result = run_merge(
        queryset=Volunteer.objects.filter(unit=unit),
        apply=True,
    )
    assert len(result.groups) == 1
    assert result.groups[0].keeper.pk == keeper.pk

    assert not Volunteer.objects.filter(pk=donor.pk).exists()
    assert IncidentAssignment.objects.filter(volunteer=keeper).count() == 2
    assert IncidentAssignment.objects.filter(
        incident=incident_shared,
        volunteer=keeper,
    ).exists()
    assert IncidentAssignment.objects.filter(
        incident=incident_donor_only,
        volunteer=keeper,
    ).exists()
    assert TrainingAttendance.objects.filter(volunteer=keeper).count() == 2
    assert VolunteerOfficeDutyMonth.objects.filter(volunteer=keeper).count() == 2
    # Clash month kept keeper's days_worked=5, not donor's 2.
    assert (
        VolunteerOfficeDutyMonth.objects.get(
            volunteer=keeper,
            year=2026,
            month=1,
        ).days_worked
        == 5
    )


@pytest.mark.django_db
def test_dry_run_default_does_not_delete_or_update(capsys):
    """
    Management command without ``--apply`` must leave the database unchanged.
    """
    unit = UnitFactory.create(name="UNIT DRYRUN")
    aadhaar = "666666666666"
    VolunteerFactory.create(
        unit=unit,
        name="Dry Run",
        aadhar_no=aadhaar,
        serial_no="D1",
        mobile="9000000001",
    )
    VolunteerFactory.create(
        unit=unit,
        name="dry run",
        aadhar_no=aadhaar,
        serial_no="D2",
    )

    call_command("merge_duplicate_volunteers", unit=unit.slug)
    captured = capsys.readouterr().out
    assert "DRY-RUN" in captured
    assert Volunteer.objects.filter(unit=unit).count() == 2


@pytest.mark.django_db
def test_apply_via_management_command():
    """
    ``--apply`` persists the merge end-to-end through manage.py.
    """
    unit = UnitFactory.create(name="UNIT APPLY CMD")
    aadhaar = "777777777777"
    VolunteerFactory.create(
        unit=unit,
        name="Apply Cmd",
        aadhar_no=aadhaar,
        serial_no="A1",
        mobile="9000000001",
    )
    VolunteerFactory.create(
        unit=unit,
        name="apply cmd",
        aadhar_no=aadhaar,
        serial_no="A2",
    )

    call_command("merge_duplicate_volunteers", apply=True, unit=unit.slug)
    assert Volunteer.objects.filter(unit=unit).count() == 1
    remaining = Volunteer.objects.get(unit=unit)
    assert remaining.aadhar_no == aadhaar
