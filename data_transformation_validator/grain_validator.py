"""
grain_validator.py
Validates the output grain of dbt models — checks for duplicate primary keys,
unexpected fan-outs, and grain consistency across model versions.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Counter, Dict, List, Optional, Tuple


@dataclass
class GrainDefinition:
    model_name: str
    grain_columns: List[str]  # columns that should form a unique key
    expected_row_count: Optional[int] = None
    expected_distinct_count: Optional[int] = None

    @property
    def grain_key(self) -> str:
        return " + ".join(self.grain_columns)


@dataclass
class DuplicateRecord:
    key_values: Dict[str, str]
    occurrence_count: int

    @property
    def key_repr(self) -> str:
        return ", ".join(f"{k}={v}" for k, v in self.key_values.items())


@dataclass
class GrainValidationResult:
    model_name: str
    grain_columns: List[str]
    total_rows: int
    distinct_key_count: int
    duplicate_count: int
    sample_duplicates: List[DuplicateRecord] = field(default_factory=list)
    fan_out_detected: bool = False
    fan_out_ratio: float = 1.0

    @property
    def is_valid_grain(self) -> bool:
        return self.duplicate_count == 0

    @property
    def duplicate_rate_pct(self) -> float:
        if self.total_rows == 0:
            return 0.0
        return (self.duplicate_count / self.total_rows) * 100

    @property
    def status(self) -> str:
        if self.duplicate_count == 0:
            return "PASS"
        if self.duplicate_rate_pct > 10:
            return "CRITICAL_GRAIN_VIOLATION"
        return "GRAIN_VIOLATION"


@dataclass
class GrainReport:
    results: List[GrainValidationResult]

    @property
    def pass_count(self) -> int:
        return sum(1 for r in self.results if r.is_valid_grain)

    @property
    def fail_count(self) -> int:
        return sum(1 for r in self.results if not r.is_valid_grain)

    @property
    def overall_pass(self) -> bool:
        return self.fail_count == 0

    @property
    def critical_violations(self) -> List[GrainValidationResult]:
        return [r for r in self.results if r.status == "CRITICAL_GRAIN_VIOLATION"]


def validate_grain_from_key_counts(
    model_name: str,
    grain_columns: List[str],
    key_occurrence_counts: Dict[str, int],  # key_repr -> count
    total_rows: int,
    max_sample_duplicates: int = 5,
) -> GrainValidationResult:
    """
    Validate model grain given pre-computed key occurrence counts.

    Args:
        model_name: Name of the dbt model
        grain_columns: Columns that should form the unique grain
        key_occurrence_counts: Dict mapping key repr -> row count for each key value
        total_rows: Total rows in the model output
        max_sample_duplicates: Max number of sample duplicates to include in result
    """
    duplicates = {k: v for k, v in key_occurrence_counts.items() if v > 1}
    duplicate_row_count = sum(v - 1 for v in duplicates.values())
    distinct_key_count = len(key_occurrence_counts)

    # Build sample duplicate records
    sample = []
    for key_repr, count in list(duplicates.items())[:max_sample_duplicates]:
        # Parse key repr back to dict (simple format: "col1=val1, col2=val2")
        key_dict = {}
        for part in key_repr.split(", "):
            if "=" in part:
                col, val = part.split("=", 1)
                key_dict[col.strip()] = val.strip()
        sample.append(DuplicateRecord(key_values=key_dict, occurrence_count=count))

    fan_out_ratio = total_rows / distinct_key_count if distinct_key_count > 0 else 1.0
    fan_out_detected = fan_out_ratio > 1.05  # >5% fan-out is flagged

    return GrainValidationResult(
        model_name=model_name,
        grain_columns=grain_columns,
        total_rows=total_rows,
        distinct_key_count=distinct_key_count,
        duplicate_count=duplicate_row_count,
        sample_duplicates=sample,
        fan_out_detected=fan_out_detected,
        fan_out_ratio=fan_out_ratio,
    )


def validate_grain_from_rows(
    model_name: str,
    grain_columns: List[str],
    rows: List[Dict],
    max_sample_duplicates: int = 5,
) -> GrainValidationResult:
    """
    Validate grain from a list of row dicts (in-memory validation).
    Each row is a dict with at least the grain column keys present.
    """
    key_counts: Dict[str, int] = {}

    for row in rows:
        key_parts = []
        for col in grain_columns:
            val = str(row.get(col, "NULL"))
            key_parts.append(f"{col}={val}")
        key_repr = ", ".join(key_parts)
        key_counts[key_repr] = key_counts.get(key_repr, 0) + 1

    return validate_grain_from_key_counts(
        model_name=model_name,
        grain_columns=grain_columns,
        key_occurrence_counts=key_counts,
        total_rows=len(rows),
        max_sample_duplicates=max_sample_duplicates,
    )


def validate_grain_consistency(
    model_name: str,
    grain_columns: List[str],
    current_distinct_count: int,
    baseline_distinct_count: int,
    tolerance_pct: float = 5.0,
) -> Tuple[bool, str]:
    """
    Check that grain cardinality hasn't changed unexpectedly between runs.
    Returns (is_consistent, message).
    """
    if baseline_distinct_count == 0:
        return True, f"{model_name}: No baseline grain count available."

    change_pct = abs(current_distinct_count - baseline_distinct_count) / baseline_distinct_count * 100

    if change_pct > tolerance_pct:
        direction = "increased" if current_distinct_count > baseline_distinct_count else "decreased"
        return False, (
            f"{model_name}: Grain cardinality {direction} by {change_pct:.1f}% "
            f"(current: {current_distinct_count:,}, baseline: {baseline_distinct_count:,}, "
            f"tolerance: {tolerance_pct}%). "
            "Investigate whether grain change is expected or indicates a data issue."
        )

    return True, (
        f"{model_name}: Grain consistent. "
        f"Current distinct keys: {current_distinct_count:,} vs baseline: {baseline_distinct_count:,} "
        f"({change_pct:.1f}% change)."
    )


def run_grain_validation_suite(
    validations: List[Dict],
) -> GrainReport:
    """
    Run grain validation for multiple models.

    Each item in validations is a dict with:
        model_name, grain_columns, rows (list of dicts), max_sample_duplicates (optional)
    """
    results = []
    for v in validations:
        result = validate_grain_from_rows(
            model_name=v["model_name"],
            grain_columns=v["grain_columns"],
            rows=v["rows"],
            max_sample_duplicates=v.get("max_sample_duplicates", 5),
        )
        results.append(result)
    return GrainReport(results=results)


def format_grain_report(report: GrainReport) -> str:
    lines = [
        "=== dbt Model Grain Validation Report ===",
        f"Models checked: {len(report.results)} | Pass: {report.pass_count} | Fail: {report.fail_count}",
        f"Overall: {'PASS' if report.overall_pass else 'FAIL'}",
    ]
    if report.critical_violations:
        lines.append(f"\nCRITICAL violations ({len(report.critical_violations)}):")
        for r in report.critical_violations:
            lines.append(f"  {r.model_name}: {r.duplicate_count:,} duplicate rows ({r.duplicate_rate_pct:.1f}% of total)")

    lines.append("\nAll models:")
    for r in report.results:
        status_icon = "PASS" if r.is_valid_grain else "FAIL"
        lines.append(
            f"  [{status_icon}] {r.model_name} — grain: ({r.grain_key if hasattr(r, 'grain_key') else ', '.join(r.grain_columns)}) | "
            f"rows: {r.total_rows:,} | distinct keys: {r.distinct_key_count:,} | "
            f"duplicates: {r.duplicate_count:,} | fan-out: {r.fan_out_ratio:.2f}x"
        )
        if r.sample_duplicates:
            lines.append(f"    Sample duplicates:")
            for dup in r.sample_duplicates[:3]:
                lines.append(f"      [{dup.occurrence_count}x] {dup.key_repr}")
    return "\n".join(lines)
