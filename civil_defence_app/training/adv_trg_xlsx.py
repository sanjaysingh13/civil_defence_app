"""
Parse ``Remaining volunteers in adv trg.xlsx`` for advanced-training batches.

Step 1 only cares about course headers (``Course Name:``) and mid-sheet banner
changes (``… W.E.F. …``). Volunteer row parsing is left for a later step.

The workbook is read via the OpenXML zip layout (shared strings + sheet XML)
so we do not depend on openpyxl/numpy SHM behaviour in constrained shells.
"""

from __future__ import annotations

import datetime
import re
import unicodedata
import zipfile
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree as ET

# ---------------------------------------------------------------------------
# OpenXML namespaces used by .xlsx sheet / workbook parts
# ---------------------------------------------------------------------------
_NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
_REL_NS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"

# Rows whose first cell looks like ``Course Name: 16th Basic Life Support Course``
# (space after the colon is optional — some sheets use ``Course Name:Refresher``)
_COURSE_HDR = re.compile(r"^\s*Course\s*Name\s*:\s*(.+?)\s*$", re.IGNORECASE)

# Banner / held-on text often contains ``W.E.F.`` (with flexible dots/spaces)
_WEF = re.compile(r"w\.?\s*e\.?\s*f", re.IGNORECASE)

# Individual calendar tokens as used on Indian Civil Defence forms
_DATE_TOKEN = re.compile(r"(\d{1,2})[./-](\d{1,2})[./-](\d{2,4})")

# Leading ordinal: ``16th``, ``21st``, ``22nd``, ``23rd``
_ORDINAL = re.compile(r"^(\d+)(st|nd|rd|th)\b", re.IGNORECASE)

# Sheets that are not course lists
_SKIP_SHEETS = frozenset({"Summary"})

# Synonym collapses applied after lowercasing / punctuation stripping so Excel
# titles and TrainingInstance.batch_no values compare equal when they mean
# the same programme batch (typos like ``Traning`` included).
_TITLE_REPLACEMENTS: tuple[tuple[str, str], ...] = (
    ("volunteers fire fighters", "volunteer fire fighter"),
    ("volunteer fire fighters", "volunteer fire fighter"),
    ("volunteer fire fighter course", "volunteer fire fighter"),
    ("basic life support course", "basic life support"),
    ("emergency communication course", "emergency communication"),
    ("flood rescue operations course", "flood rescue"),
    ("flood rescue operation course", "flood rescue"),
    ("flood rescue course", "flood rescue"),
    ("advance vertical rescue course", "advance vertical rescue"),
    ("advanced vertical rescue course", "advance vertical rescue"),
    ("advance warden service course", "advance warden service"),
    ("advanced warden service course", "advance warden service"),
    ("incident command course", "incident command"),
    ("conduct of training course", "conduct of training"),
    ("conduct of tranining", "conduct of training"),
    ("training of trainers course", "training of trainers"),
    ("training of trainer s course", "training of trainers"),
    ("training of trainer s", "training of trainers"),
    ("disaster response and preparedness course", "disaster response"),
    ("disaster response and preparedness", "disaster response"),
    ("disaster response preparedness course", "disaster response"),
    ("disaster response and preaparedness course", "disaster response"),
    ("disaster response and preaparedness", "disaster response"),
    ("disaster response preparedness", "disaster response"),
    ("training on modern equipment", "modern equipment"),
    ("traning on modern equipment", "modern equipment"),
    ("modern equipment course", "modern equipment"),
    ("modern equipments course", "modern equipment"),
    ("modern equipments", "modern equipment"),
    ("training on rescue with modern equipments", "modern equipment"),
    ("training on rescue with modern equipment", "modern equipment"),
    ("rescue with modern equipment course", "modern equipment"),
    ("rescue with modern equipments", "modern equipment"),
    ("rescue with modern equipment", "modern equipment"),
    (
        "chemical biological radiological nuclear first responder course",
        "cbrn first responder",
    ),
    (
        "chemical biological radiological nuclear first responder",
        "cbrn first responder",
    ),
    ("bomb safety course", "bomb safety"),
    ("collapse structure search and rescue course", "cssr"),
    ("name ", ""),
)


@dataclass(frozen=True)
class ExcelCourse:
    """One distinct training batch extracted from the workbook."""

    sheet: str
    # 1-based row where this course block starts (Course Name header or
    # first volunteer row whose banner differs from the previous course).
    start_row: int
    # Display title from ``Course Name:`` when present; otherwise derived
    # from the volunteer banner by stripping ``W.E.F.…``.
    title: str
    # Raw ``Held on:`` cell when the header row had one.
    held_on: str
    # First volunteer-row banner (or held_on) used for date parsing.
    banner: str
    # First / last calendar dates found in banner or held_on (Excel order).
    start_date: datetime.date | None
    end_date: datetime.date | None
    # Prefer banner dates over header ``Held on`` when both disagree
    # (several sheets copy the previous course's Held on into the header).
    dates_from_banner: bool


# ---------------------------------------------------------------------------
# Low-level xlsx reading
# ---------------------------------------------------------------------------


def _cell_text(cell: ET.Element, shared_strings: list[str]) -> str | None:
    """Return the display string for one ``<c>`` cell, or None if empty."""
    cell_type = cell.attrib.get("t")
    value_el = cell.find("m:v", _NS)
    if value_el is None:
        # Inline rich string (rare in this workbook)
        inline = cell.find("m:is", _NS)
        if inline is None:
            return None
        return "".join(t.text or "" for t in inline.findall(".//m:t", _NS))
    raw = value_el.text
    if raw is None:
        return None
    if cell_type == "s":
        return shared_strings[int(raw)]
    return raw


def _load_workbook_sheets(path: Path) -> tuple[list[str], dict[str, dict[int, dict[str, str]]]]:
    """
    Load every worksheet as ``{row_index: {column_letter: cell_text}}``.

    Only non-empty cells are kept. ``Summary`` is included in the dict but
    callers usually skip it via ``_SKIP_SHEETS``.
    """
    with zipfile.ZipFile(path) as zf:
        shared: list[str] = []
        if "xl/sharedStrings.xml" in zf.namelist():
            root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in root.findall("m:si", _NS):
                shared.append("".join(t.text or "" for t in si.findall(".//m:t", _NS)))

        workbook = ET.fromstring(zf.read("xl/workbook.xml"))
        sheet_meta: list[tuple[str, str]] = []
        for sheet in workbook.findall("m:sheets/m:sheet", _NS):
            name = sheet.attrib.get("name") or ""
            rid = sheet.attrib.get(f"{_REL_NS}id") or ""
            sheet_meta.append((name, rid))

        rels = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
        rid_to_target = {rel.attrib["Id"]: rel.attrib["Target"] for rel in rels}

        # Read all sheet blobs while the zip is still open
        blobs: dict[str, bytes] = {}
        for name, rid in sheet_meta:
            target = rid_to_target[rid]
            if not target.startswith("xl/"):
                target = f"xl/{target}"
            blobs[name] = zf.read(target)

    sheets_out: dict[str, dict[int, dict[str, str]]] = {}
    order: list[str] = []
    for name, _rid in sheet_meta:
        order.append(name)
        root = ET.fromstring(blobs[name])
        rows: dict[int, dict[str, str]] = {}
        for row in root.findall("m:sheetData/m:row", _NS):
            row_idx = int(row.attrib["r"])
            cells: dict[str, str] = {}
            for cell in row.findall("m:c", _NS):
                ref = cell.attrib["r"]
                col = "".join(ch for ch in ref if ch.isalpha())
                text = _cell_text(cell, shared)
                if text is not None and str(text).strip():
                    cells[col] = str(text).strip()
            if cells:
                rows[row_idx] = cells
        sheets_out[name] = rows
    return order, sheets_out


# ---------------------------------------------------------------------------
# Date + title helpers
# ---------------------------------------------------------------------------


def parse_date_token(token: str) -> datetime.date | None:
    """Parse ``DD.MM.YYYY`` / ``DD-MM-YY`` (2-digit years → 2000+)."""
    match = re.fullmatch(
        r"(\d{1,2})[./-](\d{1,2})[./-](\d{2,4})",
        token.strip(),
    )
    if not match:
        return None
    day, month, year = int(match.group(1)), int(match.group(2)), int(match.group(3))
    if year < 100:
        year += 2000
    try:
        return datetime.date(year, month, day)
    except ValueError:
        return None


def first_last_dates(text: str | None) -> tuple[datetime.date | None, datetime.date | None]:
    """
    Return the earliest and latest parseable dates in ``text``.

    Text after ``Except`` / ``except`` is discarded first so excluded days
    (``17.07.2023 to 27.07.2023 (Except 23.07.2023)``) do not become the end
    date. Remaining tokens use chronological min/max so multi-segment
    schedules still span the full window.
    """
    if not text:
        return None, None
    cleaned = text.replace("\xa0", " ")
    # Drop exclusion clauses (and anything after them)
    cleaned = re.split(r"\bexcept\b", cleaned, maxsplit=1, flags=re.IGNORECASE)[0]
    dates: list[datetime.date] = []
    for match in _DATE_TOKEN.finditer(cleaned):
        parsed = parse_date_token(match.group(0))
        if parsed is not None:
            dates.append(parsed)
    if not dates:
        return None, None
    return min(dates), max(dates)


def normalize_course_title(raw: str) -> str:
    """
    Casefold + strip punctuation + apply synonym map for fuzzy batch matching.
    """
    text = unicodedata.normalize("NFKC", raw or "")
    text = text.lower().replace("&", " and ")
    # Drop duration footnotes like ``(5 days)`` before punctuation stripping
    text = re.sub(r"\(\s*\d+\s*days?\s*\)", " ", text)
    text = re.sub(r"[^a-z0-9]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    for old, new in _TITLE_REPLACEMENTS:
        text = text.replace(old, new)
    return re.sub(r"\s+", " ", text).strip()


def title_from_banner(banner: str) -> str:
    """
    Derive a course title from a volunteer banner by cutting at ``W.E.F.``.
    """
    if not banner:
        return ""
    parts = _WEF.split(banner, maxsplit=1)
    title = parts[0].strip(" ,.-")
    return title


def alnum_key(text: str) -> str:
    """Letters+digits only, lowercased — tolerates ``Traning`` vs spaces."""
    return re.sub(r"[^a-z0-9]", "", (text or "").casefold())


def extract_ordinal(text: str) -> int | None:
    """Return leading ordinal number (``16th`` → 16) or None."""
    match = _ORDINAL.search((text or "").strip())
    return int(match.group(1)) if match else None


def programme_core(text: str) -> str:
    """
    Normalised title with leading ordinal removed.

    Used so ``35th Basic Life Support`` and ``36th Basic Life Support`` share
    the same programme core (Excel typo in banner vs Course Name), while
    ``Conduct of Training`` vs ``Training of Trainers`` do not.
    """
    stripped = re.sub(
        r"^\d+(st|nd|rd|th)\s+",
        "",
        (text or "").strip(),
        flags=re.IGNORECASE,
    )
    return normalize_course_title(stripped)


# ---------------------------------------------------------------------------
# Course extraction (Course Name headers + banner mid-block switches)
# ---------------------------------------------------------------------------


def _row_course_header(cells: dict[str, str]) -> str | None:
    """Return the title after ``Course Name:`` if this row is a header."""
    for value in cells.values():
        match = _COURSE_HDR.match(value)
        if match:
            return match.group(1).strip().rstrip(",")
    return None


def _row_held_on(cells: dict[str, str], title_cell: str | None = None) -> str | None:
    """
    Find a date-bearing cell on a Course Name header row (the ``Held on`` value).
    """
    for value in cells.values():
        if title_cell is not None and value == title_cell:
            continue
        if re.search(r"held\s*on", value, re.IGNORECASE):
            continue
        if _COURSE_HDR.match(value):
            continue
        if _DATE_TOKEN.search(value):
            return value
    return None


def _row_banner(cells: dict[str, str]) -> str | None:
    """Prefer a W.E.F. banner; otherwise any long course-like date string."""
    wef_hit: str | None = None
    date_hit: str | None = None
    for value in cells.values():
        if _COURSE_HDR.match(value):
            continue
        if _WEF.search(value) and _DATE_TOKEN.search(value):
            wef_hit = value
            break
        if date_hit is None and _DATE_TOKEN.search(value) and "course" in value.lower():
            date_hit = value
    return wef_hit or date_hit


def iter_excel_courses(path: Path) -> list[ExcelCourse]:
    """
    Walk every data sheet and emit one ``ExcelCourse`` per distinct batch.

    Boundaries:
      1. A ``Course Name:`` header always starts a new course.
      2. A volunteer-row banner whose normalised title differs from the
         current course also starts a new course (Traing_718 nests TOT
         under Conduct without a new Course Name header).
    """
    order, sheets = _load_workbook_sheets(path)
    courses: list[ExcelCourse] = []

    for sheet_name in order:
        if sheet_name in _SKIP_SHEETS:
            continue
        rows = sheets[sheet_name]
        if not rows:
            continue

        current_title: str | None = None
        current_held: str = ""
        current_banner: str = ""
        current_start_row: int | None = None
        current_norm: str | None = None

        def flush() -> None:
            """Append the in-progress course using the best date source."""
            nonlocal current_title, current_held, current_banner, current_start_row
            nonlocal current_norm
            if current_title is None or current_start_row is None:
                return
            banner_start, banner_end = first_last_dates(current_banner)
            held_start, held_end = first_last_dates(current_held)
            # Prefer banner when it has dates (header Held on is sometimes stale)
            if banner_start is not None:
                start_d, end_d = banner_start, banner_end
                from_banner = True
            else:
                start_d, end_d = held_start, held_end
                from_banner = False
            courses.append(
                ExcelCourse(
                    sheet=sheet_name,
                    start_row=current_start_row,
                    title=current_title,
                    held_on=current_held,
                    banner=current_banner,
                    start_date=start_d,
                    end_date=end_d,
                    dates_from_banner=from_banner,
                )
            )
            current_title = None
            current_held = ""
            current_banner = ""
            current_start_row = None
            current_norm = None

        for row_idx in sorted(rows):
            cells = rows[row_idx]
            header_title = _row_course_header(cells)
            if header_title is not None:
                flush()
                held = _row_held_on(cells, title_cell=next(
                    (v for v in cells.values() if _COURSE_HDR.match(v)),
                    None,
                ))
                current_title = header_title
                current_held = held or ""
                current_banner = ""
                current_start_row = row_idx
                current_norm = normalize_course_title(header_title)
                continue

            banner = _row_banner(cells)
            if banner is None:
                continue

            banner_title = title_from_banner(banner)
            banner_norm = normalize_course_title(banner_title) if banner_title else ""
            banner_core = programme_core(banner_title) if banner_title else ""
            current_core = programme_core(current_title or "") if current_title else ""

            # Mid-block course switch without Course Name header.
            # Only when the *programme* changes (Conduct → TOT), not when the
            # ordinal alone disagrees with the Course Name (35th header /
            # 36th banner typo on Casualty_488).
            if (
                current_core
                and banner_core
                and banner_core != current_core
                and len(banner_core) >= 8
            ):
                flush()
                current_title = banner_title
                current_held = ""
                current_banner = banner
                current_start_row = row_idx
                current_norm = banner_norm
                continue

            # First content after a header: capture banner for dates
            if current_title is not None and not current_banner:
                current_banner = banner
                # If header title was empty-ish, prefer banner title
                if not current_title.strip() and banner_title:
                    current_title = banner_title
                    current_norm = normalize_course_title(banner_title)

        flush()

    return courses


# ---------------------------------------------------------------------------
# Matching against TrainingInstance rows (pure; no ORM writes)
# ---------------------------------------------------------------------------


@dataclass
class MatchResult:
    """Outcome of matching one Excel course to zero-or-more DB instances."""

    course: ExcelCourse
    # ``OK`` | ``TITLE_FIX`` | ``DATE_FIX`` | ``CREATE`` | ``AMBIGUOUS`` | ``UNMATCHED``
    status: str
    instance_pk: int | None = None
    instance_batch_no: str = ""
    instance_start: datetime.date | None = None
    instance_end: datetime.date | None = None
    instance_training: str = ""
    note: str = ""


def _titles_compatible(excel_title: str, batch_no: str) -> bool:
    """
    True when titles refer to the same batch.

    Rules:
      * Reject bare ordinals like ``23rd`` / ``23rd`` alone (too short).
      * If both sides have an ordinal number, the numbers must agree
        (``21st`` matches ``21th``; ``15th TOT`` does not match plain
        ``Training of Trainers``).
      * Otherwise compare programme cores / alnum keys with containment,
        but only when the shorter side has enough substance (≥ 12 chars
        normalised, or ≥ 10 alnum chars).
    """
    batch = (batch_no or "").strip()
    if not batch:
        return False
    # Bare ordinal or tiny label — never a reliable match alone
    if re.fullmatch(r"\d+(st|nd|rd|th)", batch, flags=re.IGNORECASE):
        return False

    excel_ord = extract_ordinal(excel_title)
    batch_ord = extract_ordinal(batch)
    if excel_ord is not None and batch_ord is not None and excel_ord != batch_ord:
        return False
    # Excel has an ordinal but batch_no does not → only allow if cores match
    # AND we will still prefer date disambiguation; treat as compatible only
    # when cores are equal (not mere containment of a short generic name).
    excel_core = programme_core(excel_title)
    batch_core = programme_core(batch)
    if not excel_core or not batch_core:
        return False

    if excel_ord is not None and batch_ord is None:
        # Generic DB batch like ``Training of Trainers`` / ``Refresher Course``
        # must not absorb numbered Excel courses via fuzzy title alone.
        return False
    if excel_ord is None and batch_ord is not None:
        return False

    if excel_core == batch_core:
        return True

    a = normalize_course_title(excel_title)
    b = normalize_course_title(batch)
    if a == b:
        return True

    shorter, longer = (a, b) if len(a) <= len(b) else (b, a)
    if len(shorter) >= 12 and shorter in longer:
        return True

    aa, bb = alnum_key(excel_title), alnum_key(batch)
    if not aa or not bb:
        return False
    if aa == bb:
        return True
    short_alnum, long_alnum = (aa, bb) if len(aa) <= len(bb) else (bb, aa)
    if len(short_alnum) >= 10 and short_alnum in long_alnum:
        return True
    return False


def match_course_to_instances(
    course: ExcelCourse,
    instances: list[dict],
) -> MatchResult:
    """
    Match one Excel course against pre-loaded instance dicts.

    Each ``instances`` item must have keys:
      pk, batch_no, start_date, end_date, training_name
    """
    exact: list[dict] = []
    fuzzy: list[dict] = []
    for inst in instances:
        batch = inst.get("batch_no") or ""
        if not batch:
            continue
        if normalize_course_title(batch) == normalize_course_title(course.title):
            exact.append(inst)
        elif _titles_compatible(course.title, batch):
            fuzzy.append(inst)

    ranked = exact or fuzzy
    kind = "exact" if exact else ("fuzzy" if fuzzy else None)

    # Disambiguate identical batch_no values (e.g. many ``Refresher Course``)
    if len(ranked) > 1 and course.start_date is not None:
        by_date = [i for i in ranked if i.get("start_date") == course.start_date]
        if len(by_date) == 1:
            ranked = by_date
        elif len(by_date) > 1:
            ranked = by_date
        elif not by_date:
            # No exact start_date hit among title matches → ambiguous / unmatched
            ranked = []

    # Date + programme keyword fallback when title match failed
    if not ranked and course.start_date is not None:
        title_core = programme_core(course.title)
        excel_ord = extract_ordinal(course.title)
        date_hits: list[dict] = []
        for inst in instances:
            if inst.get("start_date") != course.start_date:
                continue
            batch = inst.get("batch_no") or ""
            batch_ord = extract_ordinal(batch)
            if excel_ord is not None and batch_ord is not None and excel_ord != batch_ord:
                continue
            prog = programme_core(inst.get("training_name") or "")
            batch_core = programme_core(batch)
            if title_core and (
                title_core == prog
                or title_core == batch_core
                or (len(title_core) >= 12 and (title_core in prog or prog in title_core))
                or _titles_compatible(course.title, batch)
            ):
                date_hits.append(inst)
        if len(date_hits) == 1:
            ranked = date_hits
            kind = "date_prog"
        elif len(date_hits) > 1:
            return MatchResult(
                course=course,
                status="AMBIGUOUS",
                note=f"date+programme hits: {[i['pk'] for i in date_hits[:5]]}",
            )

    if len(ranked) > 1:
        return MatchResult(
            course=course,
            status="AMBIGUOUS",
            note=f"candidates: {[(i['pk'], i.get('batch_no'), i.get('start_date')) for i in ranked[:5]]}",
        )

    if not ranked:
        # Special-case: known missing 15th TOT, or 21th↔21st Disaster Response
        # (ordinal suffix typo prevents fuzzy until we also try ordinal+core).
        ordinal_core_hit = _match_by_ordinal_and_core(course, instances)
        if ordinal_core_hit is not None:
            ranked = [ordinal_core_hit]
            kind = "fuzzy"
        else:
            return MatchResult(
                course=course,
                status="CREATE" if _looks_like_missing_tot(course) else "UNMATCHED",
                note="no TrainingInstance matched",
            )

    inst = ranked[0]
    status = "OK"
    notes: list[str] = []
    if kind == "fuzzy":
        status = "TITLE_FIX"
        notes.append("batch_no spelling differs from Excel title")
    if (
        course.start_date is not None
        and inst.get("start_date") is not None
        and course.start_date != inst["start_date"]
    ):
        status = "DATE_FIX"
        notes.append(
            f"Excel start {course.start_date} vs DB {inst['start_date']}"
        )
    if (
        course.end_date is not None
        and inst.get("end_date") is not None
        and course.end_date != inst["end_date"]
        and status == "OK"
    ):
        # End-date-only drift is still a date fix worth reporting
        status = "DATE_FIX"
        notes.append(f"Excel end {course.end_date} vs DB {inst['end_date']}")
    if inst.get("start_date") is None and course.start_date is not None:
        status = "DATE_FIX"
        notes.append("DB start_date is empty; Excel has dates")

    return MatchResult(
        course=course,
        status=status,
        instance_pk=inst["pk"],
        instance_batch_no=inst.get("batch_no") or "",
        instance_start=inst.get("start_date"),
        instance_end=inst.get("end_date"),
        instance_training=inst.get("training_name") or "",
        note="; ".join(notes),
    )


def _match_by_ordinal_and_core(
    course: ExcelCourse,
    instances: list[dict],
) -> dict | None:
    """
    Match ``21st …`` Excel to DB ``21th …`` (wrong ordinal suffix) by number+core.
    """
    excel_ord = extract_ordinal(course.title)
    if excel_ord is None:
        return None
    excel_core = programme_core(course.title)
    if not excel_core:
        return None
    hits: list[dict] = []
    for inst in instances:
        batch = inst.get("batch_no") or ""
        batch_ord = extract_ordinal(batch)
        if batch_ord != excel_ord:
            continue
        if programme_core(batch) == excel_core:
            hits.append(inst)
    if len(hits) == 1:
        return hits[0]
    if len(hits) > 1 and course.start_date is not None:
        by_date = [i for i in hits if i.get("start_date") == course.start_date]
        if len(by_date) == 1:
            return by_date[0]
        # Prefer empty-date DB rows when Excel has dates (pk 158 case)
        undated = [i for i in hits if i.get("start_date") is None]
        if len(undated) == 1:
            return undated[0]
    if len(hits) == 1:
        return hits[0]
    return None


def _looks_like_missing_tot(course: ExcelCourse) -> bool:
    """Heuristic: Traing sheet TOT banner with no DB row yet."""
    core = programme_core(course.title)
    return core == "training of trainers" and course.sheet.startswith("Traing")


# ---------------------------------------------------------------------------
# Known Step-1 corrections (Excel is source of truth)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class KnownInstanceFix:
    """Explicit DB correction applied by ``--apply``."""

    pk: int
    new_batch_no: str | None = None
    new_start: datetime.date | None = None
    new_end: datetime.date | None = None
    reason: str = ""


# PKs discovered during planning; verified again at apply time by batch_no.
KNOWN_INSTANCE_FIXES: tuple[KnownInstanceFix, ...] = (
    KnownInstanceFix(
        pk=112,
        new_batch_no="23rd Incident Command Course",
        reason="typo 23nd → 23rd",
    ),
    KnownInstanceFix(
        pk=113,
        new_batch_no="25th Incident Command Course",
        reason="typo 25nd → 25th",
    ),
    KnownInstanceFix(
        pk=158,
        new_batch_no="21st Disaster Response & Preparedness Course",
        new_start=datetime.date(2025, 10, 13),
        new_end=datetime.date(2025, 10, 17),
        reason="typo 21th → 21st; fill missing dates from Excel",
    ),
    KnownInstanceFix(
        pk=232,
        new_start=datetime.date(2017, 3, 3),
        new_end=datetime.date(2017, 3, 10),
        reason="7th Bomb Safety dates inverted/wrong in DB",
    ),
    KnownInstanceFix(
        pk=130,
        new_start=datetime.date(2017, 4, 17),
        new_end=datetime.date(2017, 4, 28),
        reason="16th Modern Equipment: use volunteer banner dates, not stale Held on",
    ),
    KnownInstanceFix(
        pk=153,
        new_start=datetime.date(2018, 5, 23),
        new_end=datetime.date(2018, 5, 29),
        reason="14th Disaster Response had 12th's dates",
    ),
    KnownInstanceFix(
        pk=120,
        new_batch_no="24th Training on Modern Equipment",
        reason="align spelling (Excel had Traning)",
    ),
    KnownInstanceFix(
        pk=110,
        new_batch_no="33rd Rescue with Modern Equipments",
        reason="align Excel title wording",
    ),
    KnownInstanceFix(
        pk=143,
        new_batch_no="12th Advanced Warden Service Course",
        reason="strip erroneous 'Name: ' prefix from batch_no",
    ),
)


@dataclass(frozen=True)
class KnownCreateSpec:
    """TrainingInstance that must be created because it is absent from the DB."""

    training_name: str
    batch_no: str
    start_date: datetime.date
    end_date: datetime.date
    reason: str


KNOWN_CREATES: tuple[KnownCreateSpec, ...] = (
    KnownCreateSpec(
        training_name="TOT",
        batch_no="15TH TRAINING OF TRAINER'S COURSE",
        start_date=datetime.date(2016, 6, 16),
        end_date=datetime.date(2016, 6, 22),
        reason="Traing_718 mid-block TOT without Course Name header; missing in DB",
    ),
    KnownCreateSpec(
        training_name="Refresher Course",
        batch_no="Refresher Course",
        start_date=datetime.date(2024, 7, 8),
        end_date=datetime.date(2024, 7, 26),
        reason="Rescue_2160 Refresher 08.07.2024–26.07.2024 missing in DB",
    ),
)


# ---------------------------------------------------------------------------
# Volunteer rows (Step 2)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ExcelVolunteerRow:
    """One attendee row under a course block."""

    sheet: str
    row: int
    sl_no: str
    name: str
    gender: str
    dob_raw: str
    qualification: str
    district: str
    address: str
    certificate_no: str
    phone: str
    remarks: str


@dataclass(frozen=True)
class CourseVolunteerBlock:
    """A matched course plus the volunteer rows that belong to it."""

    course: ExcelCourse
    volunteers: tuple[ExcelVolunteerRow, ...]


# Header label → logical field (substring match, case-insensitive)
_HEADER_FIELD_KEYS: tuple[tuple[str, str], ...] = (
    ("name of the volunteer", "name"),
    ("name of volunteer", "name"),
    ("sl. no", "sl_no"),
    ("sl no", "sl_no"),
    ("gender", "gender"),
    ("dob", "dob"),
    ("date of birth", "dob"),
    ("highest educational", "qualification"),
    ("educational qualification", "qualification"),
    ("qualification", "qualification"),
    ("district", "district"),
    ("address", "address"),
    ("certificate", "certificate_no"),
    ("phone", "phone"),
    ("mobile", "phone"),
    ("remarks", "remarks"),
)

# Excel district spellings → Unit.name (casefold keys)
_DISTRICT_ALIASES: dict[str, str] = {
    "south24 pgs": "SOUTH24 PGS",
    "south 24 pgs": "SOUTH24 PGS",
    "south 24 parganas": "SOUTH24 PGS",
    "south24 parganas": "SOUTH24 PGS",
    "north24 pgs": "NORTH24 PGS",
    "north 24 pgs": "NORTH24 PGS",
    "north 24 parganas": "NORTH24 PGS",
    "north24 parganas": "NORTH24 PGS",
    "purba medinipur": "PURBA MEDINIPUR",
    "purba mednipur": "PURBA MEDINIPUR",
    "paschim medinipur": "PASCHIM MEDINIPUR",
    "purba burdwan": "PURBA BURDWAN",
    "purba bardhaman": "PURBA BURDWAN",
    "paschim burdwan": "PASCHIM BURDWAN",
    "paschim bardhaman": "PASCHIM BURDWAN",
    "uttar dinaj pur": "UTTAR DINAJ PUR",
    "uttar dinajpur": "UTTAR DINAJ PUR",
    "dakshin dinajpur": "DAKSHIN DINAJPUR",
    "cooch behar": "COOCHBEHAR",
    "coochbehar": "COOCHBEHAR",
    "darjeeling": "DARJEELING",
    "malda": "MALDA",
    "maldah": "MALDA",
    "kalimpong": "KALIMPOLNG",
    "kalimpolng": "KALIMPOLNG",
    "raiganj": "UTTAR DINAJ PUR",
    "uttar dinajpur": "UTTAR DINAJ PUR",
    "kolkata (nsa)": "KOLKATA (NSA)",
    "kolkata (csa)": "KOLKATA (CSA)",
    "kolkata (ssa)": "KOLKATA (SSA)",
    "n. s. a.": "KOLKATA (NSA)",
    "(n. s. a.)": "KOLKATA (NSA)",
}


def normalize_person_name(name: str) -> str:
    """Casefold + collapse whitespace for volunteer identity matching."""
    return re.sub(r"\s+", " ", (name or "").casefold()).strip()


def normalize_phone_digits(phone: str) -> str:
    """
    Keep digits only; for matching use the last 10 digits when longer.

    Empty string means “no usable phone”.
    """
    digits = re.sub(r"\D+", "", phone or "")
    if len(digits) >= 10:
        return digits[-10:]
    return digits


def normalize_district_key(district: str) -> str:
    """Collapse spacing/punctuation for district alias lookup."""
    text = unicodedata.normalize("NFKC", district or "")
    text = text.casefold().replace("&", " and ")
    text = re.sub(r"[^a-z0-9()]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def resolve_unit_name(district: str, unit_names_by_key: dict[str, str]) -> str | None:
    """
    Map an Excel district string to a canonical ``Unit.name``.

    ``unit_names_by_key`` maps normalize_district_key(Unit.name) → Unit.name,
    plus any aliases.
    """
    key = normalize_district_key(district)
    if not key:
        return None
    if key in unit_names_by_key:
        return unit_names_by_key[key]
    if key in _DISTRICT_ALIASES:
        alias = _DISTRICT_ALIASES[key]
        alias_key = normalize_district_key(alias)
        return unit_names_by_key.get(alias_key, alias)
    # Loose: strip parentheses content mismatches already handled; try
    # containment against known unit keys
    for ukey, uname in unit_names_by_key.items():
        if key == ukey or (len(key) >= 5 and (key in ukey or ukey in key)):
            return uname
    return None


def parse_volunteer_dob(raw: str) -> datetime.date | None:
    """
    Parse DOB from Excel: ``DD-MM-YYYY``, ``DD.MM.YYYY``, or Excel serial day.
    """
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    # Excel serial date (days since 1899-12-30)
    if re.fullmatch(r"\d+(\.\d+)?", text):
        try:
            serial = int(float(text))
        except ValueError:
            return None
        # Plausible person DOB serials are roughly 20000–50000 (≈1955–2037)
        if 15000 <= serial <= 60000:
            try:
                return datetime.date(1899, 12, 30) + datetime.timedelta(days=serial)
            except OverflowError:
                return None
        return None
    parsed = parse_date_token(text.replace("/", ".").replace("-", "."))
    if parsed is not None:
        return parsed
    # DD-MM-YYYY with dashes already tried via replace; try strptime fallbacks
    for fmt in ("%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%Y-%m-%d"):
        try:
            return datetime.datetime.strptime(text.split()[0], fmt).date()
        except ValueError:
            continue
    return None


def _header_colmap(cells: dict[str, str]) -> dict[str, str] | None:
    """
    If this row is a column header, return field→column-letter map.
    """
    mapping: dict[str, str] = {}
    for col, val in cells.items():
        low = val.casefold().strip()
        for needle, field in _HEADER_FIELD_KEYS:
            if needle in low and field not in mapping:
                mapping[field] = col
                break
    if "name" not in mapping:
        return None
    return mapping


def _parse_volunteer_row(
    sheet: str,
    row_idx: int,
    cells: dict[str, str],
    colmap: dict[str, str],
) -> ExcelVolunteerRow | None:
    """Extract one volunteer from a data row using the active column map."""
    def get(field: str) -> str:
        col = colmap.get(field)
        if not col:
            return ""
        return (cells.get(col) or "").strip()

    name = get("name")
    if not name:
        return None
    # Skip leftover header / course lines that slipped through
    if _COURSE_HDR.match(name) or "name of the volunteer" in name.casefold():
        return None
    if _WEF.search(name):
        return None

    return ExcelVolunteerRow(
        sheet=sheet,
        row=row_idx,
        sl_no=get("sl_no"),
        name=name,
        gender=get("gender"),
        dob_raw=get("dob"),
        qualification=get("qualification"),
        district=get("district"),
        address=get("address"),
        certificate_no=get("certificate_no"),
        phone=get("phone"),
        remarks=get("remarks"),
    )


def iter_course_volunteer_blocks(path: Path) -> list[CourseVolunteerBlock]:
    """
    Walk the workbook and emit each course with its volunteer rows.

    Uses the same course-boundary rules as ``iter_excel_courses``, and
    refreshes the column map whenever a ``Name of the Volunteer`` header
    appears (layouts differ per sheet).
    """
    order, sheets = _load_workbook_sheets(path)
    blocks: list[CourseVolunteerBlock] = []

    for sheet_name in order:
        if sheet_name in _SKIP_SHEETS:
            continue
        rows = sheets[sheet_name]
        if not rows:
            continue

        current_title: str | None = None
        current_held: str = ""
        current_banner: str = ""
        current_start_row: int | None = None
        current_norm: str | None = None
        current_vols: list[ExcelVolunteerRow] = []
        colmap: dict[str, str] | None = None

        def flush() -> None:
            nonlocal current_title, current_held, current_banner, current_start_row
            nonlocal current_norm, current_vols
            if current_title is None or current_start_row is None:
                return
            banner_start, banner_end = first_last_dates(current_banner)
            held_start, held_end = first_last_dates(current_held)
            if banner_start is not None:
                start_d, end_d = banner_start, banner_end
                from_banner = True
            else:
                start_d, end_d = held_start, held_end
                from_banner = False
            blocks.append(
                CourseVolunteerBlock(
                    course=ExcelCourse(
                        sheet=sheet_name,
                        start_row=current_start_row,
                        title=current_title,
                        held_on=current_held,
                        banner=current_banner,
                        start_date=start_d,
                        end_date=end_d,
                        dates_from_banner=from_banner,
                    ),
                    volunteers=tuple(current_vols),
                )
            )
            current_title = None
            current_held = ""
            current_banner = ""
            current_start_row = None
            current_norm = None
            current_vols = []

        for row_idx in sorted(rows):
            cells = rows[row_idx]

            header_title = _row_course_header(cells)
            if header_title is not None:
                flush()
                held = _row_held_on(
                    cells,
                    title_cell=next(
                        (v for v in cells.values() if _COURSE_HDR.match(v)),
                        None,
                    ),
                )
                current_title = header_title
                current_held = held or ""
                current_banner = ""
                current_start_row = row_idx
                current_norm = normalize_course_title(header_title)
                continue

            new_map = _header_colmap(cells)
            if new_map is not None:
                colmap = new_map
                continue

            banner = _row_banner(cells)
            banner_title = title_from_banner(banner) if banner else ""
            banner_norm = normalize_course_title(banner_title) if banner_title else ""
            banner_core = programme_core(banner_title) if banner_title else ""
            current_core = programme_core(current_title or "") if current_title else ""

            if (
                current_core
                and banner_core
                and banner_core != current_core
                and len(banner_core) >= 8
            ):
                flush()
                current_title = banner_title
                current_held = ""
                current_banner = banner or ""
                current_start_row = row_idx
                current_norm = banner_norm
                # This row is usually also the first volunteer of the new course
                if colmap is not None:
                    vol = _parse_volunteer_row(sheet_name, row_idx, cells, colmap)
                    if vol is not None:
                        current_vols.append(vol)
                continue

            if current_title is not None and banner and not current_banner:
                current_banner = banner

            if current_title is not None and colmap is not None:
                vol = _parse_volunteer_row(sheet_name, row_idx, cells, colmap)
                if vol is not None:
                    current_vols.append(vol)

        flush()

    return blocks


def next_serial_no_for_unit(existing_serials: list[str]) -> str:
    """
    Return max numeric ``serial_no`` among pure-digit values, plus one.

    Non-digit serials are ignored for the max. If none exist, start at ``1``.
    """
    best = 0
    for raw in existing_serials:
        text = str(raw or "").strip()
        if re.fullmatch(r"\d+", text):
            best = max(best, int(text))
    return str(best + 1)
