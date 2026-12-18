"""
Management command: match_adv_trg_instances

Step 1 of importing ``Remaining volunteers in adv trg.xlsx``:

  * Parse every course (``Course Name:`` headers + mid-block banner switches)
  * Match each course to an existing ``TrainingInstance`` (batch_no + dates)
  * Report OK / TITLE_FIX / DATE_FIX / CREATE / AMBIGUOUS / UNMATCHED
  * Optionally ``--apply`` the known DB corrections from the plan

Does **not** create volunteers or ``TrainingAttendance`` rows.

Usage::

    uv run python manage.py match_adv_trg_instances
    uv run python manage.py match_adv_trg_instances --xlsx /path/to/file.xlsx
    uv run python manage.py match_adv_trg_instances --apply
"""

from __future__ import annotations

from pathlib import Path
import re

from django.core.management.base import BaseCommand
from django.core.management.base import CommandError
from django.db import transaction

from civil_defence_app.training.adv_trg_xlsx import KNOWN_CREATES
from civil_defence_app.training.adv_trg_xlsx import KNOWN_INSTANCE_FIXES
from civil_defence_app.training.adv_trg_xlsx import MatchResult
from civil_defence_app.training.adv_trg_xlsx import _looks_like_missing_tot
from civil_defence_app.training.adv_trg_xlsx import iter_excel_courses
from civil_defence_app.training.adv_trg_xlsx import match_course_to_instances
from civil_defence_app.training.models import Training
from civil_defence_app.training.models import TrainingInstance

# Default workbook sits at the git-repo root (parent of the inner package).
# Path: …/civil_defence_app/civil_defence_app/training/management/commands/this.py
# parents[4] → repo root.
DEFAULT_XLSX_PATH = (
    Path(__file__).resolve().parents[4] / "Remaining volunteers in adv trg.xlsx"
)


class Command(BaseCommand):
    help = (
        "Match advanced-training Excel courses to TrainingInstance rows "
        "(Step 1; no attendance writes)."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--xlsx",
            type=str,
            default=str(DEFAULT_XLSX_PATH),
            help="Path to Remaining volunteers in adv trg.xlsx",
        )
        parser.add_argument(
            "--apply",
            action="store_true",
            help=(
                "Apply known batch_no/date fixes and create the missing "
                "15th TOT TrainingInstance. Without this flag the command "
                "only prints the matching report (dry-run)."
            ),
        )
        parser.add_argument(
            "--only-issues",
            action="store_true",
            help="Hide OK rows; only print non-OK statuses.",
        )

    def handle(self, *args, **options):
        xlsx_path = Path(options["xlsx"]).expanduser().resolve()
        if not xlsx_path.is_file():
            raise CommandError(f"Workbook not found: {xlsx_path}")

        apply = bool(options["apply"])
        only_issues = bool(options["only_issues"])

        self.stdout.write(f"Workbook: {xlsx_path}")
        self.stdout.write(f"Mode:     {'APPLY' if apply else 'DRY-RUN (report only)'}\n")

        courses = iter_excel_courses(xlsx_path)
        self.stdout.write(f"Parsed {len(courses)} Excel course blocks\n")

        instances = self._load_instances()
        results = [match_course_to_instances(c, instances) for c in courses]

        self._print_report(results, only_issues=only_issues)
        self._print_summary(results)

        if apply:
            # First pass for matching (before writes)
            self._apply_known_fixes()
            self._apply_match_driven_fixes(results)
            # Re-match after fixes so the user sees post-apply status
            instances = self._load_instances()
            results_after = [match_course_to_instances(c, instances) for c in courses]
            self.stdout.write("\n=== After --apply re-match (issues only) ===")
            self._print_report(results_after, only_issues=True)
            self.stdout.write("\n=== After --apply re-match summary ===")
            self._print_summary(results_after)
        else:
            self.stdout.write(
                self.style.WARNING(
                    "\nDry-run only. Re-run with --apply to write the known "
                    "TrainingInstance fixes / create the missing 15th TOT batch."
                )
            )
            self.stdout.write(
                "Pause here for review before Step 2 "
                "(volunteer matching / TrainingAttendance)."
            )

    # ------------------------------------------------------------------
    # DB helpers
    # ------------------------------------------------------------------

    def _load_instances(self) -> list[dict]:
        """Snapshot TrainingInstance fields used by the pure matcher."""
        qs = TrainingInstance.objects.select_related("training").order_by("pk")
        return [
            {
                "pk": ti.pk,
                "batch_no": ti.batch_no or "",
                "start_date": ti.start_date,
                "end_date": ti.end_date,
                "training_name": ti.training.name,
            }
            for ti in qs
        ]

    def _print_report(self, results: list[MatchResult], *, only_issues: bool) -> None:
        current_sheet: str | None = None
        for result in results:
            if only_issues and result.status == "OK":
                continue
            course = result.course
            if course.sheet != current_sheet:
                current_sheet = course.sheet
                self.stdout.write(self.style.MIGRATE_HEADING(f"\n## {current_sheet}"))

            line = (
                f"  R{course.start_row}: {course.title!r} "
                f"xlsx={course.start_date}/{course.end_date} "
                f"→ [{result.status}]"
            )
            if result.instance_pk is not None:
                line += (
                    f" ti={result.instance_pk} "
                    f"batch={result.instance_batch_no!r} "
                    f"db={result.instance_start}/{result.instance_end} "
                    f"({result.instance_training})"
                )
            if result.note:
                line += f" | {result.note}"
            style = self._status_style(result.status)
            self.stdout.write(style(line) if style else line)

    def _status_style(self, status: str):
        if status == "OK":
            return self.style.SUCCESS
        if status in {"TITLE_FIX", "DATE_FIX", "CREATE"}:
            return self.style.WARNING
        if status in {"AMBIGUOUS", "UNMATCHED"}:
            return self.style.ERROR
        return None

    def _print_summary(self, results: list[MatchResult]) -> None:
        counts: dict[str, int] = {}
        for result in results:
            counts[result.status] = counts.get(result.status, 0) + 1
        self.stdout.write("\n=== Summary ===")
        for status in (
            "OK",
            "TITLE_FIX",
            "DATE_FIX",
            "CREATE",
            "AMBIGUOUS",
            "UNMATCHED",
        ):
            if status in counts:
                self.stdout.write(f"  {status}: {counts[status]}")
        self.stdout.write(f"  TOTAL: {len(results)}")

    def _apply_known_fixes(self) -> None:
        """Write the plan's confirmed TrainingInstance corrections."""
        self.stdout.write(self.style.MIGRATE_HEADING("\n=== Applying known fixes ==="))
        with transaction.atomic():
            for fix in KNOWN_INSTANCE_FIXES:
                try:
                    ti = TrainingInstance.objects.select_related("training").get(pk=fix.pk)
                except TrainingInstance.DoesNotExist:
                    self.stdout.write(
                        self.style.ERROR(f"  Missing pk={fix.pk} ({fix.reason}) — skipped")
                    )
                    continue

                changed: list[str] = []
                if fix.new_batch_no is not None and ti.batch_no != fix.new_batch_no:
                    changed.append(f"batch_no {ti.batch_no!r} → {fix.new_batch_no!r}")
                    ti.batch_no = fix.new_batch_no
                if fix.new_start is not None and ti.start_date != fix.new_start:
                    changed.append(f"start {ti.start_date} → {fix.new_start}")
                    ti.start_date = fix.new_start
                if fix.new_end is not None and ti.end_date != fix.new_end:
                    changed.append(f"end {ti.end_date} → {fix.new_end}")
                    ti.end_date = fix.new_end

                if changed:
                    ti.save()
                    self.stdout.write(
                        self.style.SUCCESS(
                            f"  Updated pk={ti.pk}: {'; '.join(changed)} ({fix.reason})"
                        )
                    )
                else:
                    self.stdout.write(f"  pk={ti.pk}: already up to date ({fix.reason})")

            for spec in KNOWN_CREATES:
                training = Training.objects.filter(name=spec.training_name).first()
                if training is None:
                    self.stdout.write(
                        self.style.ERROR(
                            f"  Cannot create {spec.batch_no!r}: "
                            f"Training {spec.training_name!r} missing"
                        )
                    )
                    continue

                existing = TrainingInstance.objects.filter(
                    training=training,
                    batch_no__iexact=spec.batch_no,
                    start_date=spec.start_date,
                ).first()
                if existing is not None:
                    self.stdout.write(
                        f"  Create skipped — already exists pk={existing.pk} "
                        f"({spec.reason})"
                    )
                    continue

                # Also skip if any instance already has these exact dates under TOT
                # with a near-identical title (idempotent re-runs).
                near = TrainingInstance.objects.filter(
                    training=training,
                    start_date=spec.start_date,
                    end_date=spec.end_date,
                ).first()
                if near is not None:
                    self.stdout.write(
                        f"  Create skipped — date match pk={near.pk} "
                        f"batch={near.batch_no!r} ({spec.reason})"
                    )
                    continue

                created = TrainingInstance.objects.create(
                    training=training,
                    batch_no=spec.batch_no,
                    start_date=spec.start_date,
                    end_date=spec.end_date,
                    notes="Created by match_adv_trg_instances from Remaining volunteers in adv trg.xlsx",
                )
                self.stdout.write(
                    self.style.SUCCESS(
                        f"  Created pk={created.pk} {spec.batch_no!r} "
                        f"{spec.start_date}–{spec.end_date} ({spec.reason})"
                    )
                )

    def _apply_match_driven_fixes(self, results: list[MatchResult]) -> None:
        """
        Sync TITLE_FIX / DATE_FIX / CREATE outcomes using Excel as source of truth.

        Known explicit fixes run first; this pass covers remaining matched rows
        (e.g. Land Slide end date, cosmetic batch_no alignment).
        """
        self.stdout.write(
            self.style.MIGRATE_HEADING("\n=== Applying match-driven Excel sync ===")
        )
        with transaction.atomic():
            for result in results:
                course = result.course
                if result.status == "CREATE" and _looks_like_missing_tot(course):
                    # Handled by KNOWN_CREATES; skip duplicate create here
                    continue
                if result.instance_pk is None:
                    continue
                if result.status not in {"TITLE_FIX", "DATE_FIX"}:
                    continue

                ti = TrainingInstance.objects.get(pk=result.instance_pk)
                changed: list[str] = []

                # Align batch_no to Excel title when spelling differs
                if result.status == "TITLE_FIX" or (
                    result.status == "DATE_FIX"
                    and "spelling" in (result.note or "")
                ):
                    new_batch = course.title.strip()
                    # Drop trailing parenthetical duration notes from Excel titles
                    new_batch = re.sub(
                        r"\s*\(\s*\d+\s*days?\s*\)\s*$",
                        "",
                        new_batch,
                        flags=re.IGNORECASE,
                    ).strip()
                    # Some DB rows were seeded with a literal ``Name: `` prefix
                    new_batch = re.sub(
                        r"^name:\s*",
                        "",
                        new_batch,
                        flags=re.IGNORECASE,
                    ).strip()
                    if new_batch and ti.batch_no != new_batch:
                        changed.append(f"batch_no {ti.batch_no!r} → {new_batch!r}")
                        ti.batch_no = new_batch

                if course.start_date is not None and ti.start_date != course.start_date:
                    changed.append(f"start {ti.start_date} → {course.start_date}")
                    ti.start_date = course.start_date
                if course.end_date is not None and ti.end_date != course.end_date:
                    changed.append(f"end {ti.end_date} → {course.end_date}")
                    ti.end_date = course.end_date

                if changed:
                    ti.save()
                    self.stdout.write(
                        self.style.SUCCESS(
                            f"  Synced pk={ti.pk} from {course.sheet} R{course.start_row}: "
                            + "; ".join(changed)
                        )
                    )
