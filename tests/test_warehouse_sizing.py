"""Tests for snowflake_optimisation_advisor.warehouse_sizing_advisor"""
import pytest
from snowflake_optimisation_advisor.warehouse_sizing_advisor import (
    WorkloadMetrics,
    recommend_warehouse_size,
    compute_workload_metrics_from_profiles,
    format_sizing_report,
    WAREHOUSE_CREDITS_PER_HOUR,
)


def make_metrics(
    name="test_workload",
    avg_ms=10000,
    p95_ms=30000,
    max_ms=60000,
    avg_gb=2.0,
    avg_rows=10000,
    concurrent=3,
    query_count=100,
    spill_count=0,
    oom_count=0,
    queue_ms=0.0,
) -> WorkloadMetrics:
    return WorkloadMetrics(
        workload_name=name,
        avg_execution_ms=avg_ms,
        p95_execution_ms=p95_ms,
        max_execution_ms=max_ms,
        avg_bytes_scanned_gb=avg_gb,
        avg_rows_processed=avg_rows,
        concurrent_query_count=concurrent,
        query_count=query_count,
        spill_to_disk_count=spill_count,
        oom_error_count=oom_count,
        queuing_time_ms=queue_ms,
    )


def test_small_fast_workload_gets_xsmall():
    metrics = make_metrics(avg_ms=1000, p95_ms=3000, max_ms=5000, avg_gb=0.1, concurrent=1)
    rec = recommend_warehouse_size(metrics)
    assert rec.recommended_size == "X-SMALL"


def test_medium_workload_gets_medium_or_higher():
    metrics = make_metrics(avg_ms=30000, p95_ms=90000, max_ms=120000, avg_gb=5.0, concurrent=5)
    rec = recommend_warehouse_size(metrics)
    assert rec.recommended_size in ("MEDIUM", "LARGE", "X-LARGE")


def test_heavy_scan_workload_gets_at_least_medium():
    metrics = make_metrics(avg_ms=20000, p95_ms=60000, max_ms=90000, avg_gb=15.0, concurrent=2)
    rec = recommend_warehouse_size(metrics)
    sizes = ["MEDIUM", "LARGE", "X-LARGE", "2X-LARGE", "3X-LARGE", "4X-LARGE"]
    assert rec.recommended_size in sizes


def test_very_long_p95_gets_xlarge_or_higher():
    metrics = make_metrics(p95_ms=700_000, avg_ms=300000, max_ms=900000, avg_gb=50.0)
    rec = recommend_warehouse_size(metrics)
    assert rec.recommended_size == "X-LARGE"


def test_memory_pressure_upsizes():
    metrics = make_metrics(spill_count=50, query_count=100, avg_ms=5000, p95_ms=15000, avg_gb=1.0)
    rec = recommend_warehouse_size(metrics, current_warehouse_size="X-SMALL")
    # Spill count >10% of query count should trigger upsize
    assert rec.is_upsize or rec.recommended_size in ("MEDIUM", "LARGE", "X-LARGE")


def test_oom_error_triggers_upsize():
    metrics = make_metrics(oom_count=5, avg_ms=5000, p95_ms=15000, avg_gb=1.0)
    rec = recommend_warehouse_size(metrics, current_warehouse_size="X-SMALL")
    assert rec.recommended_size != "X-SMALL"


def test_high_concurrency_recommends_multiple_clusters():
    metrics = make_metrics(concurrent=20, avg_ms=5000, p95_ms=10000)
    rec = recommend_warehouse_size(metrics)
    assert rec.recommended_max_cluster_count >= 2


def test_low_concurrency_single_cluster():
    metrics = make_metrics(concurrent=2, avg_ms=5000, p95_ms=10000)
    rec = recommend_warehouse_size(metrics)
    assert rec.recommended_max_cluster_count == 1


def test_dbt_workload_short_auto_suspend():
    metrics = make_metrics(name="dbt", avg_ms=5000, p95_ms=10000)
    rec = recommend_warehouse_size(metrics)
    assert rec.auto_suspend_seconds <= 120


def test_compute_workload_metrics_from_profiles():
    exec_times = [5000, 8000, 12000, 15000, 20000]
    bytes_gb = [1.0, 1.5, 2.0, 1.8, 2.5]
    rows = [1000, 2000, 3000, 2500, 4000]
    metrics = compute_workload_metrics_from_profiles("analytics", exec_times, bytes_gb, rows, concurrent_peak=4)
    assert metrics.avg_execution_ms == pytest.approx(sum(exec_times) / len(exec_times))
    assert metrics.concurrent_query_count == 4
    assert metrics.query_count == 5


def test_p95_calculation():
    exec_times = [1000, 2000, 3000, 4000, 5000, 6000, 7000, 8000, 9000, 10000]
    metrics = compute_workload_metrics_from_profiles("test", exec_times, [0.1]*10, [100]*10)
    # P95 of 10 items — index = max(0, int(10*0.95)-1) = max(0, 9-1) = 8 -> value 9000
    assert metrics.p95_execution_ms == 9000


def test_downsize_detection():
    metrics = make_metrics(avg_ms=500, p95_ms=1000, avg_gb=0.05, concurrent=1)
    rec = recommend_warehouse_size(metrics, current_warehouse_size="X-LARGE")
    assert rec.is_downsize


def test_format_sizing_report_contains_workload():
    metrics = make_metrics(name="my_etl_workload")
    rec = recommend_warehouse_size(metrics)
    report = format_sizing_report([rec])
    assert "my_etl_workload" in report
    assert "Recommended" in report


def test_empty_exec_times_handled():
    metrics = compute_workload_metrics_from_profiles("empty", [], [], [])
    assert metrics.avg_execution_ms == 0
    assert metrics.query_count == 0
