"""
null_rate_tracker.py
Tracks null rates across model versions, flags regressions in data completeness,
and generates per-column null rate trend analysis.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple
from datetime import datetime


@dataclass
class ColumnNullStats:
    column_name: str
    total_rows: int
    null_count: int
    run_id: str = ""
    model_name: str = ""
    measured_at: Optional[str] = None

    @property
    def null_rate(self) -> float:
        if self.total_rows == 0:
            return 0.0
        return self.null_count / self.total_rows

    @property
    def null_rate_pct(self) -> float:
        return self.null_rate * 100

    @property
    def non_null_count(self) -> int:
        return self.total_rows - self.null_count


@dataclass
class NullRateRegressionResult:
    column_name: str
    model_name: str
    previous_null_rate: float
    current_null_rate: float
    regression_threshold: float
    is_regression: bool
    message: str

    @property
    def regression_magnitude(self) -> float:
        return self.current_null_rate - self.previous_null_rate


@dataclass
class NullRateReport:
    model_name: str
    run_id: str
    column_stats: List[ColumnNullStats]
    regressions: List[NullRateRegressionResult] = field(default_factory=list)

    @property
    def columns_with_nulls(self) -> List[ColumnNullStats]:
        return [c for c in self.column_stats if c.null_count > 0]

    @property
    def fully_null_columns(self) -> List[ColumnNullStats]:
        return [c for c in self.column_stats if c.null_rate == 1.0]

    @property
    def has_regressions(self) -> bool:
        return len(self.regressions) > 0

    @property
    def regression_count(self) -> int:
        return sum(1 for r in self.regressions if r.is_regression)


def compute_null_stats(
    model_name: str,
    column_data: Dict[str, Tuple[int, int]],  # column_name -> (total_rows, null_count)
    run_id: str = "",
) -> List[ColumnNullStats]:
    """
    Compute null statistics for all columns in a model.

    Args:
        model_name: Name of the dbt model
        column_data: Dict of {column_name: (total_rows, null_count)}
        run_id: Optional run identifier for tracking

    Returns:
        List of ColumnNullStats, one per column
    """
    return [
        ColumnNullStats(
            column_name=col,
            total_rows=total,
            null_count=null_ct,
            run_id=run_id,
            model_name=model_name,
            measured_at=datetime.utcnow().isoformat(),
        )
        for col, (total, null_ct) in column_data.items()
    ]


def detect_null_rate_regression(
    current_stats: List[ColumnNullStats],
    baseline_stats: List[ColumnNullStats],
    model_name: str,
    regression_threshold_pct: float = 5.0,  # 5 percentage point increase is a regression
) -> List[NullRateRegressionResult]:
    """
    Compare current null rates against baseline. Flag regressions.

    Args:
        current_stats: Current run column stats
        baseline_stats: Previous run or baseline column stats
        model_name: Model being evaluated
        regression_threshold_pct: Allowed null rate increase (percentage points)
    """
    baseline_lookup: Dict[str, ColumnNullStats] = {s.column_name: s for s in baseline_stats}
    results = []

    for current in current_stats:
        baseline = baseline_lookup.get(current.column_name)
        if baseline is None:
            # New column — no baseline to compare
            results.append(NullRateRegressionResult(
                column_name=current.column_name,
                model_name=model_name,
                previous_null_rate=0.0,
                current_null_rate=current.null_rate,
                regression_threshold=regression_threshold_pct / 100,
                is_regression=False,
                message=f"New column '{current.column_name}' — no baseline available.",
            ))
            continue

        delta_pct = (current.null_rate - baseline.null_rate) * 100
        is_regression = delta_pct > regression_threshold_pct

        if current.null_rate == 1.0 and baseline.null_rate < 1.0:
            message = (
                f"CRITICAL: Column '{current.column_name}' is now 100% NULL "
                f"(was {baseline.null_rate_pct:.1f}% null in baseline). "
                "Possible upstream data loss or transformation logic error."
            )
            is_regression = True
        elif is_regression:
            message = (
                f"NULL RATE REGRESSION: '{current.column_name}' increased from "
                f"{baseline.null_rate_pct:.1f}% to {current.null_rate_pct:.1f}% "
                f"(+{delta_pct:.1f}pp, threshold: +{regression_threshold_pct}pp). "
                "Check upstream source freshness and transformation logic."
            )
        else:
            message = (
                f"'{current.column_name}': {current.null_rate_pct:.1f}% null "
                f"(baseline: {baseline.null_rate_pct:.1f}%, delta: {delta_pct:+.1f}pp) — within threshold."
            )

        results.append(NullRateRegressionResult(
            column_name=current.column_name,
            model_name=model_name,
            previous_null_rate=baseline.null_rate,
            current_null_rate=current.null_rate,
            regression_threshold=regression_threshold_pct / 100,
            is_regression=is_regression,
            message=message,
        ))

    return results


def build_null_rate_report(
    model_name: str,
    run_id: str,
    column_data: Dict[str, Tuple[int, int]],
    baseline_column_data: Optional[Dict[str, Tuple[int, int]]] = None,
    regression_threshold_pct: float = 5.0,
) -> NullRateReport:
    """
    Build a complete null rate report for a model run.
    Optionally compares against baseline to detect regressions.
    """
    current_stats = compute_null_stats(model_name, column_data, run_id)
    regressions: List[NullRateRegressionResult] = []

    if baseline_column_data:
        baseline_stats = compute_null_stats(model_name, baseline_column_data, "baseline")
        regressions = detect_null_rate_regression(
            current_stats, baseline_stats, model_name, regression_threshold_pct
        )

    return NullRateReport(
        model_name=model_name,
        run_id=run_id,
        column_stats=current_stats,
        regressions=regressions,
    )


def format_null_rate_report(report: NullRateReport) -> str:
    lines = [
        "=== Null Rate Report ===",
        f"Model: {report.model_name} | Run: {report.run_id}",
        f"Columns: {len(report.column_stats)} | Columns with nulls: {len(report.columns_with_nulls)}",
        f"Regressions: {report.regression_count}",
    ]
    if report.fully_null_columns:
        lines.append(f"\nCRITICAL — 100% null columns: {[c.column_name for c in report.fully_null_columns]}")
    if report.has_regressions:
        lines.append("\nNull rate regressions:")
        for r in report.regressions:
            if r.is_regression:
                lines.append(f"  FAIL: {r.message}")
    lines.append("\nColumn null rates:")
    for s in sorted(report.column_stats, key=lambda x: -x.null_rate):
        bar = "█" * int(s.null_rate_pct / 5)
        lines.append(f"  {s.column_name:<40} {s.null_rate_pct:5.1f}%  {bar}")
    return "\n".join(lines)
