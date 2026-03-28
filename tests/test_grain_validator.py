"""Tests for data_transformation_validator.grain_validator"""
import pytest
from data_transformation_validator.grain_validator import (
    validate_grain_from_rows,
    validate_grain_from_key_counts,
    validate_grain_consistency,
    run_grain_validation_suite,
    format_grain_report,
    GrainValidationResult,
)


def make_rows(id_range, customer_id=None):
    rows = []
    for i in id_range:
        row = {"order_id": str(i)}
        if customer_id is not None:
            row["customer_id"] = str(customer_id)
        rows.append(row)
    return rows


def test_unique_grain_passes():
    rows = [{"order_id": str(i)} for i in range(100)]
    result = validate_grain_from_rows("fct_orders", ["order_id"], rows)
    assert result.is_valid_grain
    assert result.status == "PASS"


def test_duplicate_grain_fails():
    rows = [{"order_id": "1"}, {"order_id": "1"}, {"order_id": "2"}]
    result = validate_grain_from_rows("fct_orders", ["order_id"], rows)
    assert not result.is_valid_grain
    assert result.duplicate_count == 1


def test_composite_grain_passes():
    rows = [
        {"order_id": "1", "line_id": "1"},
        {"order_id": "1", "line_id": "2"},
        {"order_id": "2", "line_id": "1"},
    ]
    result = validate_grain_from_rows("fct_order_lines", ["order_id", "line_id"], rows)
    assert result.is_valid_grain


def test_composite_grain_fails_on_duplicate():
    rows = [
        {"order_id": "1", "line_id": "1"},
        {"order_id": "1", "line_id": "1"},  # Duplicate
    ]
    result = validate_grain_from_rows("fct_order_lines", ["order_id", "line_id"], rows)
    assert not result.is_valid_grain
    assert result.duplicate_count >= 1


def test_grain_total_rows_correct():
    rows = [{"id": str(i)} for i in range(50)]
    result = validate_grain_from_rows("m", ["id"], rows)
    assert result.total_rows == 50


def test_distinct_key_count():
    rows = [{"id": str(i)} for i in range(50)]
    result = validate_grain_from_rows("m", ["id"], rows)
    assert result.distinct_key_count == 50


def test_sample_duplicates_populated():
    rows = [{"id": "1"}, {"id": "1"}, {"id": "2"}, {"id": "2"}, {"id": "3"}]
    result = validate_grain_from_rows("m", ["id"], rows, max_sample_duplicates=5)
    assert len(result.sample_duplicates) >= 2


def test_fan_out_ratio_no_fan_out():
    rows = [{"id": str(i)} for i in range(10)]
    result = validate_grain_from_rows("m", ["id"], rows)
    assert result.fan_out_ratio == pytest.approx(1.0)


def test_fan_out_ratio_with_duplicates():
    rows = [{"id": "1"}, {"id": "1"}, {"id": "2"}, {"id": "2"}]
    result = validate_grain_from_rows("m", ["id"], rows)
    # 4 rows, 2 distinct keys -> ratio = 2.0
    assert result.fan_out_ratio == pytest.approx(2.0)
    assert result.fan_out_detected is True


def test_validate_grain_from_key_counts():
    key_counts = {"id=1": 1, "id=2": 1, "id=3": 2}
    result = validate_grain_from_key_counts("m", ["id"], key_counts, total_rows=4)
    assert result.duplicate_count == 1
    assert not result.is_valid_grain


def test_critical_grain_violation_high_duplicate_rate():
    rows = [{"id": str(i % 5)} for i in range(100)]  # 5 distinct keys, 100 rows -> 20x fan-out
    result = validate_grain_from_rows("m", ["id"], rows)
    assert result.status == "CRITICAL_GRAIN_VIOLATION"


def test_validate_grain_consistency_consistent():
    is_consistent, msg = validate_grain_consistency("fct_orders", ["order_id"], 10000, 10000)
    assert is_consistent


def test_validate_grain_consistency_regression():
    is_consistent, msg = validate_grain_consistency("fct_orders", ["order_id"], 8000, 10000, tolerance_pct=5.0)
    assert not is_consistent
    assert "cardinality" in msg.lower()


def test_validate_grain_consistency_no_baseline():
    is_consistent, msg = validate_grain_consistency("m", ["id"], 1000, 0)
    assert is_consistent  # No baseline = no regression


def test_run_grain_validation_suite():
    validations = [
        {"model_name": "fct_orders", "grain_columns": ["order_id"], "rows": [{"order_id": str(i)} for i in range(10)]},
        {"model_name": "fct_bad", "grain_columns": ["id"], "rows": [{"id": "1"}, {"id": "1"}]},
    ]
    report = run_grain_validation_suite(validations)
    assert report.pass_count == 1
    assert report.fail_count == 1
    assert not report.overall_pass


def test_format_grain_report_output():
    validations = [
        {"model_name": "fct_orders", "grain_columns": ["order_id"], "rows": [{"order_id": str(i)} for i in range(5)]},
    ]
    report = run_grain_validation_suite(validations)
    output = format_grain_report(report)
    assert "fct_orders" in output
    assert "PASS" in output
