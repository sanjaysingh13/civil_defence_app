"""
Unit tests for personnel.service_log helpers.

These functions only depend on the standard library and Django timezone
utilities — no database required for the overlap / summary tests below.
"""

from __future__ import annotations

from datetime import date
from datetime import datetime

from django.utils import timezone

from civil_defence_app.personnel.service_log import ServiceLogRow
from civil_defence_app.personnel.service_log import build_year_summary
from civil_defence_app.personnel.service_log import days_overlap_calendar_year
from civil_defence_app.personnel.service_log import effective_end_date_for_row
from civil_defence_app.personnel.service_log import inclusive_days_between


def test_inclusive_days_between_counts_endpoints():
    """Inclusive range: same start and end counts as one day."""
    d0 = date(2026, 3, 1)
    d1 = date(2026, 3, 5)
    assert inclusive_days_between(d0, d1) == 5


def test_days_overlap_calendar_year_splits_across_january():
    """A range crossing New Year contributes days to each year separately."""
    start = date(2025, 12, 30)
    end = date(2026, 1, 2)
    assert days_overlap_calendar_year(start, end, 2025) == 2
    assert days_overlap_calendar_year(start, end, 2026) == 2


def test_build_year_summary_empty():
    """No deployments → empty summary list."""
    assert build_year_summary([]) == []


def test_build_year_summary_operational_excluded_from_total(monkeypatch):
    """
    Operational (incident) days stay informational;
    Total = Office + QRT + Bandobust + Training.
    """
    fixed = timezone.make_aware(datetime(2026, 6, 15, 12, 0, 0))
    monkeypatch.setattr(timezone, "localdate", lambda: fixed.date())
    monkeypatch.setattr(timezone, "now", lambda: fixed)

    rows = [
        ServiceLogRow(
            deployment_kind="OPERATIONAL",
            label="X",
            period_start=date(2026, 3, 1),
            period_end=date(2026, 3, 3),
            incident_pk=1,
            sort_key=fixed,
        ),
        ServiceLogRow(
            deployment_kind="OFFICE",
            label="Office duty",
            period_start=date(2026, 3, 1),
            period_end=date(2026, 3, 31),
            incident_pk=None,
            sort_key=fixed,
            office_days_credited=10,
            office_credit_year=2026,
        ),
        ServiceLogRow(
            deployment_kind="QRT",
            label="QRT duty",
            period_start=date(2026, 4, 1),
            period_end=date(2026, 4, 30),
            incident_pk=None,
            sort_key=fixed,
            office_days_credited=20,
            office_credit_year=2026,
        ),
        ServiceLogRow(
            deployment_kind="BANDOBUST",
            label="Festival",
            period_start=date(2026, 1, 9),
            period_end=date(2026, 1, 16),
            incident_pk=None,
            sort_key=fixed,
            bandobust_pk=1,
        ),
        ServiceLogRow(
            deployment_kind="TRAINING",
            label="Aapda Mitra — Batch 1",
            period_start=date(2026, 5, 1),
            period_end=date(2026, 5, 5),
            incident_pk=None,
            sort_key=fixed,
            training_instance_pk=11,
        ),
    ]
    summary = build_year_summary(rows)
    assert len(summary) == 1
    row = summary[0]
    assert row["year"] == 2026
    assert row["operational_days"] == 3
    assert row["office_days"] == 10
    assert row["qrt_days"] == 20
    # 9 Jan–16 Jan inclusive = 8 days
    assert row["bandobust_days"] == 8
    # 1 May–5 May inclusive = 5 days
    assert row["training_days"] == 5
    assert row["extraordinary_days"] == 0
    assert row["total_days"] == 10 + 20 + 8 + 5


def test_build_year_summary_extraordinary_counts_toward_total(monkeypatch):
    """Extraordinary incident periods add to total_days; QRT-basis do not."""
    fixed = timezone.make_aware(datetime(2026, 6, 15, 12, 0, 0))
    monkeypatch.setattr(timezone, "localdate", lambda: fixed.date())
    rows = [
        ServiceLogRow(
            deployment_kind="OPERATIONAL",
            label="QRT stint",
            period_start=date(2026, 3, 1),
            period_end=date(2026, 3, 2),
            incident_pk=1,
            sort_key=fixed,
        ),
        ServiceLogRow(
            deployment_kind="EXTRAORDINARY",
            label="Extra force",
            period_start=date(2026, 3, 10),
            period_end=date(2026, 3, 12),
            incident_pk=1,
            sort_key=fixed,
        ),
    ]
    summary = build_year_summary(rows)
    assert summary[0]["operational_days"] == 2 + 3
    assert summary[0]["extraordinary_days"] == 3
    assert summary[0]["total_days"] == 3


def test_build_year_summary_bandobust_spans_months_and_years():
    """
    Bandobust start/end across month and year boundaries split correctly.
    """
    fixed = timezone.make_aware(datetime(2026, 2, 1, 12, 0, 0))
    rows = [
        ServiceLogRow(
            deployment_kind="BANDOBUST",
            label="Cross year",
            period_start=date(2025, 12, 30),
            period_end=date(2026, 1, 2),
            incident_pk=None,
            sort_key=fixed,
            bandobust_pk=2,
        ),
    ]
    summary = build_year_summary(rows)
    by_year = {r["year"]: r for r in summary}
    assert by_year[2025]["bandobust_days"] == 2
    assert by_year[2025]["total_days"] == 2
    assert by_year[2025]["operational_days"] == 0
    assert by_year[2026]["bandobust_days"] == 2
    assert by_year[2026]["total_days"] == 2


def test_build_year_summary_training_spans_years():
    """Training instance dates split across New Year like Bandobust."""
    fixed = timezone.make_aware(datetime(2026, 2, 1, 12, 0, 0))
    rows = [
        ServiceLogRow(
            deployment_kind="TRAINING",
            label="Cross-year course",
            period_start=date(2025, 12, 28),
            period_end=date(2026, 1, 3),
            incident_pk=None,
            sort_key=fixed,
            training_instance_pk=22,
        ),
    ]
    summary = build_year_summary(rows)
    by_year = {r["year"]: r for r in summary}
    # 28–31 Dec = 4 days; 1–3 Jan = 3 days
    assert by_year[2025]["training_days"] == 4
    assert by_year[2025]["total_days"] == 4
    assert by_year[2026]["training_days"] == 3
    assert by_year[2026]["total_days"] == 3


def test_build_year_summary_office_monthly_credit_not_full_month_range():
    """
    Monthly CSV aggregates credit a fixed day count to one calendar year,
    not the inclusive span of first–last day of month (which would over-count).
    """
    fixed = timezone.make_aware(datetime(2026, 6, 15, 12, 0, 0))
    rows = [
        ServiceLogRow(
            deployment_kind="OFFICE",
            label="Office duty — Mar 2026 (10 days)",
            period_start=date(2026, 3, 1),
            period_end=date(2026, 3, 31),
            incident_pk=None,
            sort_key=fixed,
            office_days_credited=10,
            office_credit_year=2026,
        ),
    ]
    summary = build_year_summary(rows)
    assert len(summary) == 1
    assert summary[0]["year"] == 2026
    assert summary[0]["office_days"] == 10
    assert summary[0]["total_days"] == 10


def test_effective_end_date_for_row_uses_today_when_open(monkeypatch):
    """Open deployments (period_end None) use the mocked local date for totals."""
    fixed = date(2026, 4, 1)
    monkeypatch.setattr(timezone, "localdate", lambda: fixed)
    row = ServiceLogRow(
        deployment_kind="OFFICE",
        label="Office duty",
        period_start=date(2026, 3, 1),
        period_end=None,
        incident_pk=None,
        sort_key=timezone.now(),
    )
    assert effective_end_date_for_row(row) == fixed
