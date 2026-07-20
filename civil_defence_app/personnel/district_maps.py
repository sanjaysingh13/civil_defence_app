"""
District / unit name maps for Excel, docx, and MIS Portal imports.

Source files use mixed-case district labels; the database stores canonical
``Unit.name`` values (e.g. ``NORTH24 PGS``, ``PASCHIM BURDWAN``).

``UNIT_NAME_MAP`` — equipment Excel and fleet docx imports.
``MIS_DISTRICT_MAP`` — MIS Portal volunteer Excel; extends the base map with
    spelling variants from that file and maps all Kolkata rows to NSA.
"""

from __future__ import annotations

# Maps external district label → DB Unit.name, or None to skip the row.
UNIT_NAME_MAP: dict[str, str | None] = {
    "Alipurduar": "ALIPURDUAR",
    "Bankura": "BANKURA",
    "Birbhum": "BIRBHUM",
    "Coochbehar": "COOCHBEHAR",
    "Cooch Bihar": "COOCHBEHAR",  # fleet docx spelling
    "Dakshin Dinajpur": "DAKSHIN DINAJPUR",
    "Darjeeling": "DARJEELING",
    "Howrah": "HOWRAH",
    "Hooghly": "HOOGHLY",
    "Jalpaiguri": "JALPAIGURI",
    "Jhargram": "JHARGRAM",
    "Kalimpong": "KALIMPOLNG",  # DB typo — preserve
    "Malda": "MALDA",
    "Murshidabad": "MURSHIDABAD",
    "Nadia": "NADIA",
    "North 24 Pgs": "NORTH24 PGS",
    "Paschim Bardhaman": "PASCHIM BURDWAN",
    "Paschim Medinipur": "PASCHIM MEDINIPUR",
    "Purba Medinipur": "PURBA MEDINIPUR",
    "Purba Bardhaman": "PURBA BURDWAN",
    "Purulia": "PURULIA",
    "South 24 Pgs": "SOUTH24 PGS",
    "Uttar Dinajpur": "UTTAR DINAJ PUR",
    "CCDTI": "CCDTI",
    "WBCEF": "WBCEF",
    "WWCD": "WWCD",
    # Equipment/fleet: one row covers 3 Kolkata DB units — cannot auto-split.
    "Kolkata": None,
    "Total": None,
}

# MIS Portal Excel uses different spellings; Kolkata → KOLKATA (NSA) per import policy.
MIS_DISTRICT_MAP: dict[str, str | None] = {
    **UNIT_NAME_MAP,
    "Cooch Behar": "COOCHBEHAR",
    "Maldah": "MALDA",
    "North 24 Parganas": "NORTH24 PGS",
    "South 24 Parganas": "SOUTH24 PGS",
    "Paschinm Bardhaman": "PASCHIM BURDWAN",
    "Kolkata": "KOLKATA (NSA)",
}

# Districts where Excel label differs from DB name (for pre-flight reports).
MIS_DISTRICT_VARIANTS: dict[str, str] = {
  k: v
  for k, v in MIS_DISTRICT_MAP.items()
  if v and k.upper().replace(" ", "") != v.replace(" ", "")
}
