"""
Service log helpers for volunteers.

Days *served* (wage basis) come from:

  * OFFICE         — monthly CSV with nature_of_duty = O
  * QRT            — monthly CSV with nature_of_duty = Q
  * BANDOBUST      — inclusive calendar days from BandobustDuty start–end
  * TRAINING       — inclusive calendar days from TrainingInstance start–end
                     (via TrainingAttendance; not entered in the monthly CSV)
  * EXTRAORDINARY  — incident assignment periods with deployment_basis =
                     EXTRAORDINARY (force beyond available QRTs)

OPERATIONAL (QRT-basis incident periods) still appear in the deployment log
and as an informational ``operational_days`` column, but they do **not** add
to ``total_days`` (QRT wages already come from the monthly CSV).

When a volunteer is on training, Office/QRT CSV days for that month should be
reduced manually so the duties do not double-count (operational practice).

Calendar-day counting uses inclusive ranges. Periods that span multiple years
are split so each year receives only the overlap with that year's Jan 1–Dec 31.
Monthly CSV credits use ``days_worked`` for the credit year only (not the
month's inclusive day span).
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date
from datetime import datetime
from typing import Any

from django.utils import timezone

from civil_defence_app.personnel.models import DutyNature

# ─────────────────────────────────────────────────────────────────────────────
# DATA STRUCTURE FOR ONE ROW IN THE SERVICE LOG TABLE
# ─────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class ServiceLogRow:
    """
    One deployment segment shown on the volunteer detail page.

    deployment_kind values:
      OPERATIONAL — QRT-basis incident period (informational; not in total)
      EXTRAORDINARY — extraordinary incident period (counts toward total)
      OFFICE      — monthly CSV Office (O)
      QRT         — monthly CSV QRT (Q)
      BANDOBUST   — BandobustDuty date range (counts toward total)
      TRAINING    — TrainingInstance date range via attendance (counts toward total)

    When office_days_credited and office_credit_year are set (OFFICE/QRT), the
    year summary adds that many days to the matching column for that year only.

    period_end is None when still open (ongoing incident, no end_date yet).

    assigned_by_display is the UIC or HQ Admin who authorized the duty.
    """

    deployment_kind: str
    label: str
    period_start: date
    period_end: date | None
    incident_pk: int | None
    sort_key: datetime
    office_days_credited: int | None = None
    office_credit_year: int | None = None
    assigned_by_display: str | None = None
    bandobust_pk: int | None = None
    training_instance_pk: int | None = None


# ─────────────────────────────────────────────────────────────────────────────
# DATE HELPERS
# ─────────────────────────────────────────────────────────────────────────────


def _user_display_name(user) -> str | None:
    """
    Prefer the Civil Defence ``name`` field, then Django's full name, then the
    username. Returning ``None`` lets templates render an em dash when nobody
    is recorded — for example older imports before attribution existed.
    """
    if user is None:
        return None
    return (
        getattr(user, "name", None)
        or user.get_full_name()
        or getattr(user, "username", None)
        or None
    )


def local_date_from_datetime(dt: datetime | None) -> date | None:
    """Convert an aware or naive datetime to a date in the active timezone."""
    if dt is None:
        return None
    if timezone.is_naive(dt):
        dt = timezone.make_aware(dt, timezone.get_current_timezone())
    return timezone.localtime(dt).date()


def inclusive_days_between(start: date, end: date) -> int:
    """Inclusive count of calendar days from start through end (both ends count)."""
    if end < start:
        return 0
    return (end - start).days + 1


def days_overlap_calendar_year(range_start: date, range_end: date, year: int) -> int:
    """
    Return how many calendar days of [range_start, range_end] fall inside *year*.

    The volunteer may have served across a year boundary; this function only
    counts the portion inside the given *year*.
    """
    year_start = date(year, 1, 1)
    year_end = date(year, 12, 31)
    seg_start = max(range_start, year_start)
    seg_end = min(range_end, year_end)
    return inclusive_days_between(seg_start, seg_end)


# ─────────────────────────────────────────────────────────────────────────────
# BUILD LOG + YEAR SUMMARY FROM ORM OBJECTS
# ─────────────────────────────────────────────────────────────────────────────


def build_service_log_rows(volunteer) -> list[ServiceLogRow]:
    """
    Collect operational, monthly (Office/QRT), Bandobust, and Training rows.

    Expects prefetch_related on incident_assignments__incident,
    incident_assignments__periods, office_duty_months,
    bandobust_assignments__bandobust, and
    training_attendances__training_instance__training when callers optimize.
    """
    rows: list[ServiceLogRow] = []

    # ── Incident assignment periods (one log row per stint) ───────────────────
    for assignment in volunteer.incident_assignments.all():
        incident = assignment.incident
        role_part = assignment.get_role_display()
        basis_part = assignment.get_deployment_basis_display()
        counts = assignment.counts_toward_days_served
        kind = "EXTRAORDINARY" if counts else "OPERATIONAL"

        periods = list(assignment.periods.all())
        if not periods:
            # Legacy edge case: assignment without periods — skip rather than
            # inventing a full-incident span.
            continue

        for period in periods:
            start_d = period.start_date
            period_end = period.effective_end_date()
            label = f"{incident.incident_number or '—'} — {incident.title}"
            if role_part:
                label = f"{label} ({role_part})"
            if basis_part:
                label = f"{label} [{basis_part}]"
            sort_key = timezone.make_aware(
                datetime(start_d.year, start_d.month, start_d.day, 0, 0, 0),
            )
            rows.append(
                ServiceLogRow(
                    deployment_kind=kind,
                    label=label,
                    period_start=start_d,
                    period_end=period_end,
                    incident_pk=incident.pk,
                    sort_key=sort_key,
                    assigned_by_display=_user_display_name(assignment.assigned_by),
                ),
            )

    # ── Monthly CSV Office (O) or QRT (Q) ─────────────────────────────────────
    for month_row in volunteer.office_duty_months.all():
        y, m = int(month_row.year), int(month_row.month)
        _w, last_day = calendar.monthrange(y, m)
        month_start = date(y, m, 1)
        month_end = date(y, m, last_day)
        nature = getattr(month_row, "nature_of_duty", DutyNature.OFFICE) or DutyNature.OFFICE
        if nature == DutyNature.QRT:
            kind = "QRT"
            kind_label = "QRT duty"
        else:
            kind = "OFFICE"
            kind_label = "Office duty"
        label = (
            f"{kind_label} — {date(y, m, 1).strftime('%b %Y')} "
            f"({month_row.days_worked} days)"
        )
        sort_key = timezone.make_aware(datetime(y, m, last_day, 23, 59, 59))
        rows.append(
            ServiceLogRow(
                deployment_kind=kind,
                label=label,
                period_start=month_start,
                period_end=month_end,
                incident_pk=None,
                sort_key=sort_key,
                office_days_credited=month_row.days_worked,
                office_credit_year=y,
                assigned_by_display=_user_display_name(month_row.recorded_by),
            ),
        )

    # ── Bandobust detailments (count toward days served) ──────────────────────
    for assignment in volunteer.bandobust_assignments.all():
        duty = assignment.bandobust
        start_d = duty.start_date
        end_d = duty.end_date
        if start_d is None or end_d is None:
            continue
        label = f"{duty.bandobust_number or '—'} — {duty.title}"
        if duty.location_text:
            label = f"{label} ({duty.location_text})"
        # Sort by start of day on start_date so Bandobust sits with other rows.
        sort_key = timezone.make_aware(
            datetime(start_d.year, start_d.month, start_d.day, 0, 0, 0),
        )
        rows.append(
            ServiceLogRow(
                deployment_kind="BANDOBUST",
                label=label,
                period_start=start_d,
                period_end=end_d,
                incident_pk=None,
                sort_key=sort_key,
                assigned_by_display=_user_display_name(assignment.assigned_by),
                bandobust_pk=duty.pk,
            ),
        )

    # ── Training attendance (count toward days served from instance dates) ────
    # Dates live on TrainingInstance, not on the attendance row. Skip undated
    # batches so we never invent a day count from missing programme metadata.
    for attendance in volunteer.training_attendances.all():
        instance = attendance.training_instance
        start_d = instance.start_date
        end_d = instance.end_date
        if start_d is None or end_d is None:
            continue
        programme_name = (
            instance.training.name if instance.training_id else "Training"
        )
        batch_part = f"Batch {instance.batch_no}" if instance.batch_no else "Batch"
        label = f"{programme_name} — {batch_part}"
        if instance.location:
            label = f"{label} ({instance.location})"
        sort_key = timezone.make_aware(
            datetime(start_d.year, start_d.month, start_d.day, 0, 0, 0),
        )
        rows.append(
            ServiceLogRow(
                deployment_kind="TRAINING",
                label=label,
                period_start=start_d,
                period_end=end_d,
                incident_pk=None,
                sort_key=sort_key,
                assigned_by_display=_user_display_name(attendance.enrolled_by),
                training_instance_pk=instance.pk,
            ),
        )

    rows.sort(key=lambda r: r.sort_key, reverse=True)
    return rows


def effective_end_date_for_row(row: ServiceLogRow) -> date:
    """
    Last calendar day to use when counting days for *row*.

    Open deployments use today's date so year summaries stay current.
    """
    if row.period_end is not None:
        return row.period_end
    return timezone.localdate()


def _row_year_span(row: ServiceLogRow) -> tuple[int, int]:
    """Minimum and maximum calendar year this row touches for summary bounds."""
    if row.office_days_credited is not None and row.office_credit_year is not None:
        y = row.office_credit_year
        return y, y
    lo = row.period_start.year
    hi = effective_end_date_for_row(row).year
    return lo, hi


def build_year_summary(rows: list[ServiceLogRow]) -> list[dict[str, Any]]:
    """
    Produce one summary dict per calendar year that overlaps any deployment.

    ``operational_days`` is informational (QRT-basis incident experience).
    ``extraordinary_days`` count toward wages.
    ``total_days`` = office + qrt + bandobust + training + extraordinary.
    """
    if not rows:
        return []

    min_year = min(_row_year_span(r)[0] for r in rows)
    max_year = max(_row_year_span(r)[1] for r in rows)

    result: list[dict[str, Any]] = []
    for year in range(min_year, max_year + 1):
        operational_days = 0
        extraordinary_days = 0
        office_days = 0
        qrt_days = 0
        bandobust_days = 0
        training_days = 0
        for row in rows:
            if row.deployment_kind == "OPERATIONAL":
                end_d = effective_end_date_for_row(row)
                overlap = days_overlap_calendar_year(row.period_start, end_d, year)
                if overlap:
                    operational_days += overlap
                continue

            if row.deployment_kind == "EXTRAORDINARY":
                end_d = effective_end_date_for_row(row)
                overlap = days_overlap_calendar_year(row.period_start, end_d, year)
                if overlap:
                    # Show in the operational experience column *and* credit wages.
                    operational_days += overlap
                    extraordinary_days += overlap
                continue

            if row.deployment_kind in {"OFFICE", "QRT"}:
                if (
                    row.office_days_credited is not None
                    and row.office_credit_year is not None
                    and row.office_credit_year == year
                ):
                    if row.deployment_kind == "QRT":
                        qrt_days += row.office_days_credited
                    else:
                        office_days += row.office_days_credited
                continue

            if row.deployment_kind == "BANDOBUST":
                end_d = effective_end_date_for_row(row)
                overlap = days_overlap_calendar_year(row.period_start, end_d, year)
                if overlap:
                    bandobust_days += overlap
                continue

            if row.deployment_kind == "TRAINING":
                end_d = effective_end_date_for_row(row)
                overlap = days_overlap_calendar_year(row.period_start, end_d, year)
                if overlap:
                    training_days += overlap
                continue

        result.append(
            {
                "year": year,
                "operational_days": operational_days,
                "extraordinary_days": extraordinary_days,
                "office_days": office_days,
                "qrt_days": qrt_days,
                "bandobust_days": bandobust_days,
                "training_days": training_days,
                "total_days": (
                    office_days
                    + qrt_days
                    + bandobust_days
                    + training_days
                    + extraordinary_days
                ),
            },
        )
    return result
