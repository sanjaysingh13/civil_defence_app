"""
Tests for ``import_mis_aapda_mitra`` management command.
"""

from __future__ import annotations

import pandas as pd
import pytest
from django.core.management import call_command

from civil_defence_app.incidents.tests.factories import UnitFactory
from civil_defence_app.incidents.tests.factories import VolunteerFactory
from civil_defence_app.personnel.district_maps import MIS_DISTRICT_MAP
from civil_defence_app.personnel.models import Volunteer
from civil_defence_app.training.models import Training
from civil_defence_app.training.models import TrainingAttendance
from civil_defence_app.training.models import TrainingInstance
from civil_defence_app.training.models import TrainingType

CADRE_COLUMN = "Cadre or whether NCC/NYKS/NSS/CD/HG, Ex Servicemen or others"
EMERGENCY_COLUMN = "Contact of family, in case of emergency"

MIS_COLUMNS = [
    "Sl No",
    "Name",
    "Name in Local Language",
    "Gender",
    "Blood Group",
    "Date of Birth",
    "Mobile",
    "Email",
    "Aadhar Number",
    "Marital status",
    EMERGENCY_COLUMN,
    "Educational qualification",
    "Skills",
    CADRE_COLUMN,
    "State",
    "District",
    "Address",
    "Postal code",
    "MIS id",
]


def _write_mis_xlsx(path, rows: list[dict]) -> None:
    """Write a minimal MIS-format register file for tests."""
    df = pd.DataFrame(rows, columns=MIS_COLUMNS)
    df.to_excel(path, index=False, engine="openpyxl")


@pytest.mark.django_db
def test_district_map_variants() -> None:
    assert MIS_DISTRICT_MAP["Paschinm Bardhaman"] == "PASCHIM BURDWAN"
    assert MIS_DISTRICT_MAP["Kolkata"] == "KOLKATA (NSA)"
    assert MIS_DISTRICT_MAP["North 24 Parganas"] == "NORTH24 PGS"


@pytest.mark.django_db
def test_creates_new_volunteer_and_training(tmp_path) -> None:
    UnitFactory.create(name="JHARGRAM", slug="jhargram")
    xlsx = tmp_path / "mis.xlsx"
    _write_mis_xlsx(
        xlsx,
        [
            {
                "Sl No": 1,
                "Name": "Pijush Ghosh",
                "Name in Local Language": "Pijush Ghosh",
                "Gender": "Male",
                "Blood Group": "A+",
                "Date of Birth": "1980-04-16",
                "Mobile": 9933066567,
                "Email": "",
                "Aadhar Number": 657934793256,
                "Marital status": "Married",
                EMERGENCY_COLUMN: "9635193126",
                "Educational qualification": "10TH",
                "Skills": "CDV BASIC",
                CADRE_COLUMN: "Community Volunteers",
                "State": "West Bengal",
                "District": "Jhargram",
                "Address": "Vill-Mohuli",
                "Postal code": 721517,
                "MIS id": 77983,
            },
        ],
    )

    call_command("import_mis_aapda_mitra", "--xls", str(xlsx), "--skip-unit-report")

    vol = Volunteer.objects.get(aadhar_no="657934793256")
    assert vol.serial_no == "77983"
    assert vol.unit.name == "JHARGRAM"
    assert Training.objects.filter(name="Aapda Mitra").exists()
    assert TrainingAttendance.objects.filter(
        volunteer=vol,
        training_instance__training__name="Aapda Mitra",
    ).count() == 1


@pytest.mark.django_db
def test_existing_volunteer_matched_by_aadhar_name_may_differ(tmp_path) -> None:
    unit = UnitFactory.create(name="NADIA", slug="nadia")
    VolunteerFactory.create(
        unit=unit,
        name="SUKHEN PRAMANIK",
        aadhar_no="411250262219",
        serial_no="64242",
    )
    xlsx = tmp_path / "mis.xlsx"
    _write_mis_xlsx(
        xlsx,
        [
            {
                "Sl No": 8,
                "Name": "SUKHEN PRAMANICK",
                "Name in Local Language": "SUKHEN PRAMANICK",
                "Gender": "Male",
                "Blood Group": "O-",
                "Date of Birth": "1995-02-11",
                "Mobile": 9735410174,
                "Email": "",
                "Aadhar Number": 411250262219,
                "Marital status": "Unmarried",
                EMERGENCY_COLUMN: "03472252106",
                "Educational qualification": "B.A",
                "Skills": "Others",
                CADRE_COLUMN: "Civil Defence",
                "State": "West Bengal",
                "District": "Nadia",
                "Address": "RANAGHAT",
                "Postal code": 741501,
                "MIS id": 64242,
            },
        ],
    )

    call_command("import_mis_aapda_mitra", "--xls", str(xlsx), "--skip-unit-report")

    assert Volunteer.objects.filter(aadhar_no="411250262219").count() == 1
    vol = Volunteer.objects.get(aadhar_no="411250262219")
    assert vol.name == "SUKHEN PRAMANIK"
    assert TrainingAttendance.objects.filter(
        volunteer=vol,
        training_instance__training__name="Aapda Mitra",
    ).count() == 1


@pytest.mark.django_db
def test_skips_training_when_already_present(tmp_path) -> None:
    unit = UnitFactory.create(name="KOLKATA (NSA)", slug="kolkata-nsa")
    vol = VolunteerFactory.create(
        unit=unit,
        aadhar_no="123456789012",
        serial_no="M1",
    )
    training = Training.objects.create(
        name="Aapda Mitra",
        training_type=TrainingType.ADVANCED,
    )
    inst = TrainingInstance.objects.create(
        training=training,
        unit=unit,
        batch_no="TEST-BATCH",
    )
    TrainingAttendance.objects.create(volunteer=vol, training_instance=inst)

    xlsx = tmp_path / "mis.xlsx"
    _write_mis_xlsx(
        xlsx,
        [
            {
                "Sl No": 1,
                "Name": "Test Person",
                "Name in Local Language": "Test",
                "Gender": "Male",
                "Blood Group": "A+",
                "Date of Birth": "1990-01-01",
                "Mobile": 9000000000,
                "Email": "",
                "Aadhar Number": 123456789012,
                "Marital status": "Single",
                EMERGENCY_COLUMN: "",
                "Educational qualification": "",
                "Skills": "",
                CADRE_COLUMN: "",
                "State": "West Bengal",
                "District": "Kolkata",
                "Address": "",
                "Postal code": 700001,
                "MIS id": 99999,
            },
        ],
    )

    call_command("import_mis_aapda_mitra", "--xls", str(xlsx), "--skip-unit-report")

    assert TrainingAttendance.objects.filter(volunteer=vol).count() == 1


@pytest.mark.django_db
def test_dry_run_writes_nothing(tmp_path) -> None:
    UnitFactory.create(name="BANKURA", slug="bankura")
    before_v = Volunteer.objects.count()
    before_a = TrainingAttendance.objects.count()
    xlsx = tmp_path / "mis.xlsx"
    _write_mis_xlsx(
        xlsx,
        [
            {
                "Sl No": 1,
                "Name": "New Person",
                "Name in Local Language": "New",
                "Gender": "Female",
                "Blood Group": "B+",
                "Date of Birth": "1992-05-05",
                "Mobile": 9876543210,
                "Email": "a@b.com",
                "Aadhar Number": 999888777666,
                "Marital status": "Unmarried",
                EMERGENCY_COLUMN: "",
                "Educational qualification": "Graduate",
                "Skills": "",
                CADRE_COLUMN: "",
                "State": "West Bengal",
                "District": "Bankura",
                "Address": "Somewhere",
                "Postal code": 722101,
                "MIS id": 11111,
            },
        ],
    )

    call_command(
        "import_mis_aapda_mitra",
        "--xls",
        str(xlsx),
        "--dry-run",
        "--skip-unit-report",
    )

    assert Volunteer.objects.count() == before_v
    assert TrainingAttendance.objects.count() == before_a


@pytest.mark.django_db
def test_unknown_district_skipped(tmp_path) -> None:
    xlsx = tmp_path / "mis.xlsx"
    _write_mis_xlsx(
        xlsx,
        [
            {
                "Sl No": 1,
                "Name": "Nobody",
                "Name in Local Language": "",
                "Gender": "Male",
                "Blood Group": "",
                "Date of Birth": "",
                "Mobile": "",
                "Email": "",
                "Aadhar Number": 111122223333,
                "Marital status": "",
                EMERGENCY_COLUMN: "",
                "Educational qualification": "",
                "Skills": "",
                CADRE_COLUMN: "",
                "State": "West Bengal",
                "District": "Unknown District XYZ",
                "Address": "",
                "Postal code": "",
                "MIS id": 1,
            },
        ],
    )

    call_command("import_mis_aapda_mitra", "--xls", str(xlsx), "--skip-unit-report")

    assert not Volunteer.objects.filter(aadhar_no="111122223333").exists()
