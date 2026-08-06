"""
Helpers for the MHA central-database nominal roll CSV export.

The Ministry of Home Affairs request (Dec 2025) asks for six fields per
volunteer.  Column (f) is filled from ``Training`` programmes linked via
``TrainingAttendance`` — distinct names concatenated for each volunteer.
"""

from __future__ import annotations

from civil_defence_app.personnel.district_maps import MIS_DISTRICT_MAP
from civil_defence_app.personnel.models import Volunteer

STATE_NAME = "West Bengal"

# DB ``Unit.name`` → human-readable district label for the MHA report.
UNIT_TO_DISTRICT: dict[str, str] = {}
for _district, _unit in MIS_DISTRICT_MAP.items():
    if _unit:
        UNIT_TO_DISTRICT.setdefault(_unit, _district)

UNIT_TO_DISTRICT.update(
    {
        "KOLKATA (NSA)": "Kolkata",
        "KOLKATA (CSA)": "Kolkata",
        "KOLKATA (SSA)": "Kolkata",
        "Kolkata, HQ": "Kolkata (Headquarter)",
        "HQ-Unit, Kolkata": "Kolkata (Headquarter)",
        "KALIMPOLNG": "Kalimpong",
        "PASCHIM BURDWAN": "Paschim Bardhaman",
        "PURBA BURDWAN": "Purba Bardhaman",
        "NORTH24 PGS": "North 24 Parganas",
        "SOUTH24 PGS": "South 24 Parganas",
        "UTTAR DINAJ PUR": "Uttar Dinajpur",
        "COOCHBEHAR": "Cooch Behar",
        "MALDA": "Maldah",
        "COOCH BEHAR": "Cooch Behar",
    },
)

MHA_CSV_COLUMNS = [
    "State",
    "District",
    "Name",
    "CD Volunteer Registration Number/Form C Number",
    "Type of service",
    "Employed/trained in which service amongst the 12 services of CD",
]


def district_display_for_unit(unit_name: str) -> str:
    """Map a DB unit name to a report-friendly district label."""
    return UNIT_TO_DISTRICT.get(unit_name, unit_name.title())


def registration_number(volunteer: Volunteer) -> str:
    """
    Form C / CD registration identifier.

    Prefer HRMS ID when present; otherwise the unit serial number from the
    district register.
    """
    hrms = (volunteer.hrms_id or "").strip()
    if hrms:
        return hrms
    return (volunteer.serial_no or "").strip()


def service_type(volunteer: Volunteer) -> str:
    """
    Permanent vs volunteer.

    Volunteers with an HRMS ID are treated as permanent CD staff; all others
    as volunteers.
    """
    if (volunteer.hrms_id or "").strip():
        return "Permanent"
    return "Volunteer"


def concatenated_trainings(volunteer: Volunteer) -> str:
    """
    Distinct ``Training.name`` values from attendance records, sorted and joined.

    Expects ``training_attendances__training_instance__training`` to be
    prefetched when exporting large querysets.
    """
    names: set[str] = set()
    for att in volunteer.training_attendances.all():
        training = att.training_instance.training
        if training and training.name:
            names.add(training.name)
    return "; ".join(sorted(names))


def volunteer_to_mha_row(volunteer: Volunteer) -> dict[str, str]:
    """Build one MHA nominal-roll dict for a volunteer."""
    return {
        MHA_CSV_COLUMNS[0]: STATE_NAME,
        MHA_CSV_COLUMNS[1]: district_display_for_unit(volunteer.unit.name),
        MHA_CSV_COLUMNS[2]: volunteer.name,
        MHA_CSV_COLUMNS[3]: registration_number(volunteer),
        MHA_CSV_COLUMNS[4]: service_type(volunteer),
        MHA_CSV_COLUMNS[5]: concatenated_trainings(volunteer),
    }
