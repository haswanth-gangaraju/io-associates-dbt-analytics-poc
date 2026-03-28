"""Tests for data_transformation_validator.row_count_reconciler"""
import pytest
from data_transformation_validator.row_count_reconciler import (
    reconcile_row_counts,
    reconcile_pipeline_stages,
    detect_row_count_regression,
    format_reconciliation_report,
    ReconciliationResult,
    ReconciliationReport,
)


def test_equal_row_counts_pass():
    result = reconcile_row_counts(1000, 1000, "raw_orders", "stg_orders")
    assert result.is_pass
    assert result.status == "PASS"


def test_within_tolerance_passes():
    result = reconcile_row_counts(1000, 1005, "raw_orders", "stg_orders", tolerance_pct=1.0)
    assert result.is_pass


def test_outside_tolerance_fails():
    result = reconcile_row_counts(1000, 1100, "raw_orders", "stg_orders", tolerance_pct=1.0)
    assert not result.is_pass
    assert result.status != "PASS"


def test_zero_target_rows_critical_data_loss():
    result = reconcile_row_counts(10000, 0, "raw_orders", "stg_orders")
    assert result.status == "CRITICAL_DATA_LOSS"


def test_row_explosion_detected():
    result = reconcile_row_counts(100, 5000, "stg_orders", "int_orders", tolerance_pct=1.0)
    assert result.status == "ROW_EXPLOSION"


def test_data_loss_detected():
    result = reconcile_row_counts(1000, 800, "stg_orders", "int_orders", tolerance_pct=1.0)
    assert result.status == "DATA_LOSS"


def test_row_delta_calculation():
    result = reconcile_row_counts(1000, 1100, "source", "target")
    assert result.row_delta == 100


def test_row_delta_pct_calculation():
    result = reconcile_row_counts(1000, 1100, "source", "target")
    assert result.row_delta_pct == pytest.approx(10.0)


def test_expected_multiplier_one_to_many():
    # Join that doubles rows is expected
    result = reconcile_row_counts(1000, 2000, "orders", "order_items", expected_multiplier=2.0, tolerance_pct=1.0)
    assert result.is_pass


def test_expected_multiplier_aggregation():
    # Aggregation reduces rows — multiplier < 1
    result = reconcile_row_counts(10000, 5000, "events", "daily_summary", expected_multiplier=0.5, tolerance_pct=5.0)
    assert result.is_pass


def test_reconcile_pipeline_stages():
    stages = [
        {"source_name": "raw", "target_name": "stg", "source_rows": 1000, "target_rows": 999},
        {"source_name": "stg", "target_name": "int", "source_rows": 999, "target_rows": 999},
        {"source_name": "int", "target_name": "mart", "source_rows": 999, "target_rows": 0},
    ]
    report = reconcile_pipeline_stages(stages)
    assert report.pass_count == 2
    assert report.fail_count == 1
    assert len(report.critical_failures) == 1


def test_overall_pass_all_passing():
    stages = [
        {"source_name": "a", "target_name": "b", "source_rows": 1000, "target_rows": 1000},
        {"source_name": "b", "target_name": "c", "source_rows": 1000, "target_rows": 1001, "tolerance_pct": 1.0},
    ]
    report = reconcile_pipeline_stages(stages)
    assert report.overall_pass


def test_detect_row_count_regression_within_threshold():
    is_regression, msg = detect_row_count_regression(9800, 10000, "fct_orders")
    assert not is_regression


def test_detect_row_count_regression_outside_threshold():
    is_regression, msg = detect_row_count_regression(9000, 10000, "fct_orders", regression_threshold_pct=5.0)
    assert is_regression
    assert "regression" in msg.lower()


def test_detect_empty_model_is_critical_regression():
    is_regression, msg = detect_row_count_regression(0, 10000, "fct_orders")
    assert is_regression
    assert "empty" in msg.lower() or "CRITICAL" in msg


def test_detect_no_baseline_no_regression():
    is_regression, msg = detect_row_count_regression(1000, 0, "new_model")
    assert not is_regression


def test_format_reconciliation_report_output():
    stages = [
        {"source_name": "raw", "target_name": "stg", "source_rows": 1000, "target_rows": 1000},
        {"source_name": "stg", "target_name": "fct", "source_rows": 1000, "target_rows": 0},
    ]
    report = reconcile_pipeline_stages(stages)
    output = format_reconciliation_report(report)
    assert "raw" in output
    assert "PASS" in output
    assert "CRIT" in output or "FAIL" in output
