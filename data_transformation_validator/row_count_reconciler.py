"""
row_count_reconciler.py
Pre/post transformation row count checks for dbt model validation.
Detects data loss, unexpected row explosions, and reconciliation failures.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple


@dataclass
class RowCountSnapshot:
    model_or_table: str
    row_count: int
    snapshot_time: Optional[str] = None
    run_id: Optional[str] = None


@dataclass
class ReconciliationResult:
    source_name: str
    target_name: str
    source_rows: int
    target_rows: int
    expected_multiplier: float = 1.0  # e.g. 1.0 for 1:1, 2.0 for fan-out
    tolerance_pct: float = 1.0        # acceptable variance %

    @property
    def row_delta(self) -> int:
        return self.target_rows - self.source_rows

    @property
    def row_delta_pct(self) -> float:
        if self.source_rows == 0:
            return 0.0 if self.target_rows == 0 else float("inf")
        return ((self.target_rows - self.source_rows * self.expected_multiplier)
                / (self.source_rows * self.expected_multiplier)) * 100

    @property
    def is_within_tolerance(self) -> bool:
        return abs(self.row_delta_pct) <= self.tolerance_pct

    @property
    def status(self) -> str:
        if self.target_rows == 0 and self.source_rows > 0:
            return "CRITICAL_DATA_LOSS"
        if self.row_delta_pct < -self.tolerance_pct:
            return "DATA_LOSS"
        if self.row_delta_pct > self.tolerance_pct * 10:
            return "ROW_EXPLOSION"
        if not self.is_within_tolerance:
            return "OUT_OF_TOLERANCE"
        return "PASS"

    @property
    def is_pass(self) -> bool:
        return self.status == "PASS"


@dataclass
class ReconciliationReport:
    checks: List[ReconciliationResult]

    @property
    def pass_count(self) -> int:
        return sum(1 for c in self.checks if c.is_pass)

    @property
    def fail_count(self) -> int:
        return sum(1 for c in self.checks if not c.is_pass)

    @property
    def critical_failures(self) -> List[ReconciliationResult]:
        return [c for c in self.checks if c.status in ("CRITICAL_DATA_LOSS", "DATA_LOSS")]

    @property
    def overall_pass(self) -> bool:
        return self.fail_count == 0


def reconcile_row_counts(
    source_rows: int,
    target_rows: int,
    source_name: str,
    target_name: str,
    expected_multiplier: float = 1.0,
    tolerance_pct: float = 1.0,
) -> ReconciliationResult:
    """Check row counts between a source and target transformation stage."""
    return ReconciliationResult(
        source_name=source_name,
        target_name=target_name,
        source_rows=source_rows,
        target_rows=target_rows,
        expected_multiplier=expected_multiplier,
        tolerance_pct=tolerance_pct,
    )


def reconcile_pipeline_stages(
    stages: List[Dict],
) -> ReconciliationReport:
    """
    Reconcile row counts across multiple pipeline stages.

    Each item in stages is a dict with:
        source_name, target_name, source_rows, target_rows,
        expected_multiplier (optional, default 1.0),
        tolerance_pct (optional, default 1.0)
    """
    results = []
    for s in stages:
        result = reconcile_row_counts(
            source_rows=s["source_rows"],
            target_rows=s["target_rows"],
            source_name=s["source_name"],
            target_name=s["target_name"],
            expected_multiplier=s.get("expected_multiplier", 1.0),
            tolerance_pct=s.get("tolerance_pct", 1.0),
        )
        results.append(result)
    return ReconciliationReport(checks=results)


def detect_row_count_regression(
    current_rows: int,
    baseline_rows: int,
    model_name: str,
    regression_threshold_pct: float = 5.0,
) -> Tuple[bool, str]:
    """
    Detect significant row count regression compared to a baseline run.
    Returns (is_regression, message).
    """
    if baseline_rows == 0:
        return False, f"{model_name}: No baseline available for comparison."

    change_pct = (current_rows - baseline_rows) / baseline_rows * 100

    if current_rows == 0 and baseline_rows > 0:
        return True, (
            f"{model_name}: CRITICAL — output is empty (0 rows) vs baseline {baseline_rows:,} rows. "
            "Possible model logic failure or empty source data."
        )

    if change_pct < -regression_threshold_pct:
        return True, (
            f"{model_name}: Row count regression detected. "
            f"Current: {current_rows:,} vs baseline: {baseline_rows:,} "
            f"({change_pct:.1f}% change, threshold: -{regression_threshold_pct}%)"
        )

    return False, (
        f"{model_name}: Row count within expected range. "
        f"Current: {current_rows:,} vs baseline: {baseline_rows:,} ({change_pct:+.1f}%)"
    )


def format_reconciliation_report(report: ReconciliationReport) -> str:
    status_labels = {
        "PASS": "PASS",
        "DATA_LOSS": "FAIL (DATA LOSS)",
        "CRITICAL_DATA_LOSS": "CRIT (ALL ROWS LOST)",
        "ROW_EXPLOSION": "WARN (ROW EXPLOSION)",
        "OUT_OF_TOLERANCE": "WARN (OUT OF TOL)",
    }
    lines = [
        "=== Row Count Reconciliation Report ===",
        f"Checks: {len(report.checks)} | Pass: {report.pass_count} | Fail: {report.fail_count}",
        f"Overall: {'PASS' if report.overall_pass else 'FAIL'}",
    ]
    if report.critical_failures:
        lines.append("\nCRITICAL failures:")
        for c in report.critical_failures:
            lines.append(f"  {c.source_name} -> {c.target_name}: {c.row_delta:+,} rows ({c.row_delta_pct:+.2f}%)")
    lines.append("\nAll checks:")
    for c in report.checks:
        label = status_labels.get(c.status, c.status)
        lines.append(
            f"  [{label}] {c.source_name} ({c.source_rows:,}) -> {c.target_name} ({c.target_rows:,})"
            f" | delta: {c.row_delta:+,} ({c.row_delta_pct:+.2f}%) | tolerance: ±{c.tolerance_pct}%"
        )
    return "\n".join(lines)
