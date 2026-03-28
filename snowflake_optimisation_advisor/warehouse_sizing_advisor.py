"""
warehouse_sizing_advisor.py
Recommends Snowflake warehouse size based on query complexity metrics,
execution time patterns, and concurrency requirements.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple


# Snowflake warehouse sizes in order of increasing compute
WAREHOUSE_SIZES = ["X-SMALL", "SMALL", "MEDIUM", "LARGE", "X-LARGE", "2X-LARGE", "3X-LARGE", "4X-LARGE"]
WAREHOUSE_CREDITS_PER_HOUR = {
    "X-SMALL": 1,
    "SMALL": 2,
    "MEDIUM": 4,
    "LARGE": 8,
    "X-LARGE": 16,
    "2X-LARGE": 32,
    "3X-LARGE": 64,
    "4X-LARGE": 128,
}


@dataclass
class WorkloadMetrics:
    workload_name: str
    avg_execution_ms: float
    p95_execution_ms: float
    max_execution_ms: float
    avg_bytes_scanned_gb: float
    avg_rows_processed: int
    concurrent_query_count: int
    query_count: int
    spill_to_disk_count: int = 0
    oom_error_count: int = 0
    queuing_time_ms: float = 0.0

    @property
    def has_memory_pressure(self) -> bool:
        return self.spill_to_disk_count > self.query_count * 0.1

    @property
    def has_concurrency_pressure(self) -> bool:
        return self.queuing_time_ms > self.avg_execution_ms * 0.2

    @property
    def is_heavy_scan_workload(self) -> bool:
        return self.avg_bytes_scanned_gb > 10.0

    @property
    def complexity_score(self) -> float:
        """Composite score 0–100 indicating computational complexity."""
        time_score = min(40, self.p95_execution_ms / 1000)
        scan_score = min(30, self.avg_bytes_scanned_gb * 2)
        concurrency_score = min(20, self.concurrent_query_count * 2)
        spill_score = min(10, self.spill_to_disk_count)
        return time_score + scan_score + concurrency_score + spill_score


@dataclass
class WarehouseSizingRecommendation:
    workload_name: str
    current_size: Optional[str]
    recommended_size: str
    recommended_min_cluster_count: int
    recommended_max_cluster_count: int
    auto_suspend_seconds: int
    rationale: str
    estimated_cost_change_pct: float  # negative = cost reduction

    @property
    def is_upsize(self) -> bool:
        if not self.current_size:
            return False
        current_idx = WAREHOUSE_SIZES.index(self.current_size.upper()) if self.current_size.upper() in WAREHOUSE_SIZES else 0
        rec_idx = WAREHOUSE_SIZES.index(self.recommended_size.upper()) if self.recommended_size.upper() in WAREHOUSE_SIZES else 0
        return rec_idx > current_idx

    @property
    def is_downsize(self) -> bool:
        if not self.current_size:
            return False
        current_idx = WAREHOUSE_SIZES.index(self.current_size.upper()) if self.current_size.upper() in WAREHOUSE_SIZES else 0
        rec_idx = WAREHOUSE_SIZES.index(self.recommended_size.upper()) if self.recommended_size.upper() in WAREHOUSE_SIZES else 0
        return rec_idx < current_idx


def _select_warehouse_size(metrics: WorkloadMetrics) -> str:
    """Heuristic warehouse size selection based on workload characteristics."""
    score = metrics.complexity_score

    # Memory pressure overrides — must upsize
    if metrics.oom_error_count > 0 or metrics.spill_to_disk_count > metrics.query_count * 0.3:
        if score < 30:
            return "MEDIUM"
        elif score < 50:
            return "LARGE"
        else:
            return "X-LARGE"

    # Time-based sizing
    if metrics.p95_execution_ms > 600_000:  # >10 minutes P95
        return "X-LARGE"
    elif metrics.p95_execution_ms > 180_000:  # >3 minutes P95
        return "LARGE"
    elif metrics.p95_execution_ms > 60_000:  # >1 minute P95
        return "MEDIUM"
    elif metrics.avg_bytes_scanned_gb > 50:
        return "LARGE"
    elif metrics.avg_bytes_scanned_gb > 10:
        return "MEDIUM"
    elif metrics.avg_execution_ms < 5_000 and metrics.avg_bytes_scanned_gb < 1:
        return "X-SMALL"
    else:
        return "SMALL"


def _select_cluster_counts(metrics: WorkloadMetrics, base_size: str) -> Tuple[int, int]:
    """Determine min/max cluster counts for multi-cluster warehouse."""
    if metrics.concurrent_query_count <= 3:
        return 1, 1
    elif metrics.concurrent_query_count <= 10:
        return 1, 2
    elif metrics.concurrent_query_count <= 25:
        return 1, 3
    else:
        return 2, max(3, metrics.concurrent_query_count // 8)


def _select_auto_suspend(metrics: WorkloadMetrics) -> int:
    """Select appropriate auto-suspend time in seconds."""
    if metrics.workload_name.lower() in ("loading", "etl", "dbt"):
        return 60  # Short — batch jobs, idle quickly
    elif metrics.concurrent_query_count > 10:
        return 300  # Keep alive for busy interactive workloads
    else:
        return 120


def _estimate_cost_change(current: Optional[str], recommended: str) -> float:
    if not current or current.upper() not in WAREHOUSE_CREDITS_PER_HOUR:
        return 0.0
    current_credits = WAREHOUSE_CREDITS_PER_HOUR[current.upper()]
    rec_credits = WAREHOUSE_CREDITS_PER_HOUR.get(recommended.upper(), current_credits)
    if current_credits == 0:
        return 0.0
    return round((rec_credits - current_credits) / current_credits * 100, 1)


def recommend_warehouse_size(
    metrics: WorkloadMetrics,
    current_warehouse_size: Optional[str] = None,
) -> WarehouseSizingRecommendation:
    """
    Recommend a Snowflake warehouse size for a given workload profile.
    """
    recommended_size = _select_warehouse_size(metrics)
    min_clusters, max_clusters = _select_cluster_counts(metrics, recommended_size)
    auto_suspend = _select_auto_suspend(metrics)
    cost_change = _estimate_cost_change(current_warehouse_size, recommended_size)

    rationale_parts = [
        f"Complexity score: {metrics.complexity_score:.1f}/100",
        f"P95 execution time: {metrics.p95_execution_ms / 1000:.1f}s",
        f"Avg scan: {metrics.avg_bytes_scanned_gb:.1f}GB",
        f"Concurrency: {metrics.concurrent_query_count} peak queries",
    ]
    if metrics.has_memory_pressure:
        rationale_parts.append("Memory pressure detected (spill to disk)")
    if metrics.has_concurrency_pressure:
        rationale_parts.append("Concurrency pressure detected (queue time > 20% exec time)")

    return WarehouseSizingRecommendation(
        workload_name=metrics.workload_name,
        current_size=current_warehouse_size,
        recommended_size=recommended_size,
        recommended_min_cluster_count=min_clusters,
        recommended_max_cluster_count=max_clusters,
        auto_suspend_seconds=auto_suspend,
        rationale=" | ".join(rationale_parts),
        estimated_cost_change_pct=cost_change,
    )


def compute_workload_metrics_from_profiles(
    workload_name: str,
    execution_times_ms: List[float],
    bytes_scanned_gb: List[float],
    rows_processed: List[int],
    concurrent_peak: int = 1,
    spill_count: int = 0,
    oom_count: int = 0,
    avg_queue_ms: float = 0.0,
) -> WorkloadMetrics:
    """Build a WorkloadMetrics object from raw lists of measurements."""
    if not execution_times_ms:
        return WorkloadMetrics(
            workload_name=workload_name,
            avg_execution_ms=0,
            p95_execution_ms=0,
            max_execution_ms=0,
            avg_bytes_scanned_gb=0,
            avg_rows_processed=0,
            concurrent_query_count=concurrent_peak,
            query_count=0,
        )

    sorted_times = sorted(execution_times_ms)
    n = len(sorted_times)
    p95_idx = max(0, int(n * 0.95) - 1)

    return WorkloadMetrics(
        workload_name=workload_name,
        avg_execution_ms=sum(sorted_times) / n,
        p95_execution_ms=sorted_times[p95_idx],
        max_execution_ms=sorted_times[-1],
        avg_bytes_scanned_gb=sum(bytes_scanned_gb) / len(bytes_scanned_gb) if bytes_scanned_gb else 0,
        avg_rows_processed=int(sum(rows_processed) / len(rows_processed)) if rows_processed else 0,
        concurrent_query_count=concurrent_peak,
        query_count=n,
        spill_to_disk_count=spill_count,
        oom_error_count=oom_count,
        queuing_time_ms=avg_queue_ms,
    )


def format_sizing_report(recommendations: List[WarehouseSizingRecommendation]) -> str:
    lines = ["=== Snowflake Warehouse Sizing Recommendations ==="]
    for rec in recommendations:
        action = "UPSIZE" if rec.is_upsize else ("DOWNSIZE" if rec.is_downsize else "MAINTAIN")
        cost_str = (
            f"+{rec.estimated_cost_change_pct:.0f}% cost"
            if rec.estimated_cost_change_pct > 0
            else f"{rec.estimated_cost_change_pct:.0f}% cost saving"
            if rec.estimated_cost_change_pct < 0
            else "no cost change"
        )
        lines.append(f"\nWorkload: {rec.workload_name}")
        lines.append(f"  Action:       {action}")
        lines.append(f"  Current size: {rec.current_size or 'UNKNOWN'}")
        lines.append(f"  Recommended:  {rec.recommended_size} ({rec.recommended_min_cluster_count}-{rec.recommended_max_cluster_count} clusters)")
        lines.append(f"  Auto-suspend: {rec.auto_suspend_seconds}s")
        lines.append(f"  Cost impact:  {cost_str}")
        lines.append(f"  Rationale:    {rec.rationale}")
    return "\n".join(lines)
