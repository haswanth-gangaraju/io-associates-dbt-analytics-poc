"""
freshness_monitor.py
Monitors dbt source freshness against configured thresholds,
raises alerts on stale data sources, and tracks freshness history.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Dict, List, Optional
from enum import Enum


class FreshnessStatus(str, Enum):
    FRESH = "fresh"
    WARN = "warn"
    ERROR = "error"
    UNKNOWN = "unknown"


@dataclass
class FreshnessThreshold:
    warn_after_hours: float
    error_after_hours: float
    source_name: str
    table_name: str

    @property
    def warn_after_seconds(self) -> float:
        return self.warn_after_hours * 3600

    @property
    def error_after_seconds(self) -> float:
        return self.error_after_hours * 3600


@dataclass
class FreshnessCheckResult:
    source_name: str
    table_name: str
    loaded_at: Optional[datetime]
    checked_at: datetime
    threshold: FreshnessThreshold
    status: FreshnessStatus
    age_seconds: Optional[float]
    alert_message: str = ""

    @property
    def age_hours(self) -> Optional[float]:
        if self.age_seconds is None:
            return None
        return self.age_seconds / 3600

    @property
    def is_stale(self) -> bool:
        return self.status in (FreshnessStatus.WARN, FreshnessStatus.ERROR)

    @property
    def requires_immediate_action(self) -> bool:
        return self.status == FreshnessStatus.ERROR


@dataclass
class FreshnessReport:
    checked_at: datetime
    results: List[FreshnessCheckResult]

    @property
    def fresh_count(self) -> int:
        return sum(1 for r in self.results if r.status == FreshnessStatus.FRESH)

    @property
    def warn_count(self) -> int:
        return sum(1 for r in self.results if r.status == FreshnessStatus.WARN)

    @property
    def error_count(self) -> int:
        return sum(1 for r in self.results if r.status == FreshnessStatus.ERROR)

    @property
    def unknown_count(self) -> int:
        return sum(1 for r in self.results if r.status == FreshnessStatus.UNKNOWN)

    @property
    def overall_status(self) -> FreshnessStatus:
        if self.error_count > 0:
            return FreshnessStatus.ERROR
        if self.warn_count > 0:
            return FreshnessStatus.WARN
        if self.unknown_count == len(self.results):
            return FreshnessStatus.UNKNOWN
        return FreshnessStatus.FRESH

    @property
    def stale_sources(self) -> List[FreshnessCheckResult]:
        return [r for r in self.results if r.is_stale]


def check_source_freshness(
    source_name: str,
    table_name: str,
    loaded_at: Optional[datetime],
    threshold: FreshnessThreshold,
    checked_at: Optional[datetime] = None,
) -> FreshnessCheckResult:
    """
    Evaluate freshness for a single source table.

    Args:
        source_name: dbt source name (from sources.yml)
        table_name: Table identifier
        loaded_at: Timestamp of the most recent loaded row
        threshold: Freshness thresholds (warn/error hours)
        checked_at: Reference time for age calculation (defaults to now)
    """
    if checked_at is None:
        checked_at = datetime.utcnow()

    if loaded_at is None:
        return FreshnessCheckResult(
            source_name=source_name,
            table_name=table_name,
            loaded_at=None,
            checked_at=checked_at,
            threshold=threshold,
            status=FreshnessStatus.UNKNOWN,
            age_seconds=None,
            alert_message=f"Source {source_name}.{table_name}: loaded_at is NULL — freshness cannot be determined.",
        )

    age_seconds = (checked_at - loaded_at).total_seconds()

    if age_seconds >= threshold.error_after_seconds:
        status = FreshnessStatus.ERROR
        alert = (
            f"STALE ERROR: {source_name}.{table_name} is {age_seconds / 3600:.1f}h old "
            f"(error threshold: {threshold.error_after_hours}h). "
            "Downstream models may be serving outdated data."
        )
    elif age_seconds >= threshold.warn_after_seconds:
        status = FreshnessStatus.WARN
        alert = (
            f"STALE WARNING: {source_name}.{table_name} is {age_seconds / 3600:.1f}h old "
            f"(warn threshold: {threshold.warn_after_hours}h). "
            "Monitor source pipeline for delays."
        )
    else:
        status = FreshnessStatus.FRESH
        alert = ""

    return FreshnessCheckResult(
        source_name=source_name,
        table_name=table_name,
        loaded_at=loaded_at,
        checked_at=checked_at,
        threshold=threshold,
        status=status,
        age_seconds=age_seconds,
        alert_message=alert,
    )


def run_freshness_checks(
    source_tables: List[Dict],
    checked_at: Optional[datetime] = None,
) -> FreshnessReport:
    """
    Run freshness checks against a list of source table definitions.

    Each item in source_tables should be a dict with:
        source_name, table_name, loaded_at (datetime or None),
        warn_after_hours, error_after_hours
    """
    if checked_at is None:
        checked_at = datetime.utcnow()

    results = []
    for table in source_tables:
        threshold = FreshnessThreshold(
            source_name=table["source_name"],
            table_name=table["table_name"],
            warn_after_hours=table.get("warn_after_hours", 24.0),
            error_after_hours=table.get("error_after_hours", 48.0),
        )
        result = check_source_freshness(
            source_name=table["source_name"],
            table_name=table["table_name"],
            loaded_at=table.get("loaded_at"),
            threshold=threshold,
            checked_at=checked_at,
        )
        results.append(result)

    return FreshnessReport(checked_at=checked_at, results=results)


def parse_dbt_freshness_json(freshness_data: dict) -> List[FreshnessCheckResult]:
    """
    Parse a dbt freshness output JSON (from `dbt source freshness --output json`)
    into a list of FreshnessCheckResult objects.
    """
    results = []
    sources = freshness_data.get("results", [])
    for item in sources:
        source_info = item.get("node", {})
        criteria = source_info.get("freshness", {})
        warn_h = criteria.get("warn_after", {}).get("count", 24)
        error_h = criteria.get("error_after", {}).get("count", 48)

        threshold = FreshnessThreshold(
            source_name=source_info.get("source_name", ""),
            table_name=source_info.get("name", ""),
            warn_after_hours=float(warn_h),
            error_after_hours=float(error_h),
        )

        max_loaded_at_str = item.get("max_loaded_at")
        loaded_at = None
        if max_loaded_at_str:
            try:
                loaded_at = datetime.fromisoformat(max_loaded_at_str.replace("Z", "+00:00").replace("+00:00", ""))
            except ValueError:
                pass

        checked_at_str = item.get("snapshotted_at")
        checked_at = datetime.utcnow()
        if checked_at_str:
            try:
                checked_at = datetime.fromisoformat(checked_at_str.replace("Z", "+00:00").replace("+00:00", ""))
            except ValueError:
                pass

        dbt_status = item.get("status", "unknown").lower()
        status_map = {
            "pass": FreshnessStatus.FRESH,
            "warn": FreshnessStatus.WARN,
            "error": FreshnessStatus.ERROR,
        }
        status = status_map.get(dbt_status, FreshnessStatus.UNKNOWN)

        age_s = None
        if loaded_at:
            age_s = (checked_at - loaded_at).total_seconds()

        results.append(FreshnessCheckResult(
            source_name=threshold.source_name,
            table_name=threshold.table_name,
            loaded_at=loaded_at,
            checked_at=checked_at,
            threshold=threshold,
            status=status,
            age_seconds=age_s,
        ))

    return results


def format_freshness_report(report: FreshnessReport) -> str:
    status_icons = {
        FreshnessStatus.FRESH: "FRESH",
        FreshnessStatus.WARN: "WARN ",
        FreshnessStatus.ERROR: "ERROR",
        FreshnessStatus.UNKNOWN: "UNKN ",
    }
    lines = [
        "=== dbt Source Freshness Report ===",
        f"Checked at: {report.checked_at.strftime('%Y-%m-%d %H:%M:%S')} UTC",
        f"Overall status: {report.overall_status.value.upper()}",
        f"Fresh: {report.fresh_count} | Warn: {report.warn_count} | Error: {report.error_count} | Unknown: {report.unknown_count}",
    ]
    if report.stale_sources:
        lines.append("\nStale sources requiring attention:")
        for r in report.stale_sources:
            lines.append(f"  [{status_icons[r.status]}] {r.source_name}.{r.table_name}: {r.alert_message}")
    lines.append("\nAll sources:")
    for r in report.results:
        age_str = f"{r.age_hours:.1f}h old" if r.age_hours is not None else "age unknown"
        lines.append(f"  [{status_icons[r.status]}] {r.source_name}.{r.table_name} — {age_str}")
    return "\n".join(lines)
