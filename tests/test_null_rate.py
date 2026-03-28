"""Tests for data_transformation_validator.null_rate_tracker"""
import pytest
from data_transformation_validator.null_rate_tracker import (
    compute_null_stats,
    detect_null_rate_regression,
    build_null_rate_report,
    format_null_rate_report,
    ColumnNullStats,
)


def test_null_rate_zero_for_no_nulls():
    stats = compute_null_stats("fct_orders", {"order_id": (1000, 0)})
    assert stats[0].null_rate == 0.0


def test_null_rate_one_for_all_nulls():
    stats = compute_null_stats("fct_orders", {"shipping_addr": (1000, 1000)})
    assert stats[0].null_rate == 1.0


def test_null_rate_pct_calculation():
    stats = compute_null_stats("fct_orders", {"discount": (1000, 100)})
    assert stats[0].null_rate_pct == pytest.approx(10.0)


def test_non_null_count():
    stats = compute_null_stats("fct_orders", {"amount": (1000, 50)})
    assert stats[0].non_null_count == 950


def test_zero_total_rows_null_rate():
    stats = compute_null_stats("empty_model", {"col": (0, 0)})
    assert stats[0].null_rate == 0.0


def test_multiple_columns():
    col_data = {"id": (1000, 0), "name": (1000, 5), "phone": (1000, 200)}
    stats = compute_null_stats("customers", col_data)
    assert len(stats) == 3


def test_no_regression_within_threshold():
    current = compute_null_stats("m", {"col": (1000, 50)})   # 5% null
    baseline = compute_null_stats("m", {"col": (1000, 40)})  # 4% null, delta = 1pp
    results = detect_null_rate_regression(current, baseline, "m", regression_threshold_pct=5.0)
    assert not results[0].is_regression


def test_regression_detected_above_threshold():
    current = compute_null_stats("m", {"col": (1000, 200)})  # 20% null
    baseline = compute_null_stats("m", {"col": (1000, 50)})  # 5% null
    results = detect_null_rate_regression(current, baseline, "m", regression_threshold_pct=5.0)
    assert results[0].is_regression


def test_critical_regression_all_nulls():
    current = compute_null_stats("m", {"col": (1000, 1000)})  # 100% null
    baseline = compute_null_stats("m", {"col": (1000, 0)})    # 0% null
    results = detect_null_rate_regression(current, baseline, "m")
    assert results[0].is_regression
    assert "CRITICAL" in results[0].message or "100% NULL" in results[0].message


def test_new_column_no_regression():
    current = compute_null_stats("m", {"new_col": (1000, 50)})
    baseline = compute_null_stats("m", {"old_col": (1000, 50)})
    results = detect_null_rate_regression(current, baseline, "m")
    # new_col has no baseline — should not be flagged as regression
    assert not results[0].is_regression


def test_build_null_rate_report_no_baseline():
    report = build_null_rate_report("fct_orders", "run_001", {"id": (1000, 0), "amount": (1000, 50)})
    assert report.model_name == "fct_orders"
    assert len(report.column_stats) == 2
    assert len(report.regressions) == 0


def test_build_null_rate_report_with_regression():
    current_data = {"amount": (1000, 500)}   # 50% null
    baseline_data = {"amount": (1000, 10)}   # 1% null
    report = build_null_rate_report("fct_orders", "run_002", current_data, baseline_data, regression_threshold_pct=5.0)
    assert report.has_regressions
    assert report.regression_count == 1


def test_fully_null_columns_listed():
    report = build_null_rate_report("m", "run", {"id": (100, 0), "optional_col": (100, 100)})
    null_col_names = [c.column_name for c in report.fully_null_columns]
    assert "optional_col" in null_col_names
    assert "id" not in null_col_names


def test_columns_with_nulls_excludes_clean():
    report = build_null_rate_report("m", "run", {"id": (100, 0), "notes": (100, 30)})
    null_col_names = [c.column_name for c in report.columns_with_nulls]
    assert "notes" in null_col_names
    assert "id" not in null_col_names


def test_format_null_rate_report():
    report = build_null_rate_report("fct_orders", "run_001", {"id": (1000, 0), "discount": (1000, 100)})
    output = format_null_rate_report(report)
    assert "fct_orders" in output
    assert "discount" in output
    assert "id" in output
