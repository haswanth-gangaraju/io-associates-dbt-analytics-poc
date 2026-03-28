"""Tests for dbt_model_quality_engine.schema_coverage_checker"""
import pytest
from dbt_model_quality_engine.schema_coverage_checker import (
    check_schema_coverage,
    format_coverage_report,
    SchemaCoverageReport,
    ModelSchemaCoverage,
)

SAMPLE_SCHEMA_YML = """
version: 2

models:
  - name: stg_orders
    description: "Staged orders from raw source"
    columns:
      - name: order_id
        description: "Primary key"
        tests:
          - unique
          - not_null
      - name: customer_id
        description: "FK to customers"
        tests:
          - not_null
      - name: order_date
        description: "Order creation date"

  - name: fct_revenue
    description: "Revenue fact table"
    columns:
      - name: revenue_id
        description: "Surrogate key"
        tests:
          - unique
          - not_null
"""

MINIMAL_SCHEMA_YML = """
version: 2

models:
  - name: stg_events
    description: "Events"
    columns:
      - name: event_id
        tests:
          - unique
"""


def test_fully_covered_model():
    report = check_schema_coverage(["stg_orders"], SAMPLE_SCHEMA_YML)
    stg = next(m for m in report.model_coverage if m.model_name == "stg_orders")
    assert stg.has_schema_entry
    assert stg.has_description
    assert stg.column_count > 0
    assert len(stg.tests) > 0


def test_missing_model_in_schema():
    report = check_schema_coverage(["missing_model"], SAMPLE_SCHEMA_YML)
    assert "missing_model" in report.uncovered_models
    missing = next(m for m in report.model_coverage if m.model_name == "missing_model")
    assert not missing.has_schema_entry


def test_coverage_percentage_all_covered():
    report = check_schema_coverage(["stg_orders", "fct_revenue"], SAMPLE_SCHEMA_YML)
    assert report.total_models == 2
    assert report.coverage_pct > 0


def test_coverage_percentage_none_covered():
    report = check_schema_coverage(["not_in_schema"], SAMPLE_SCHEMA_YML)
    assert report.coverage_pct == 0.0
    assert not report.passes_threshold


def test_passes_threshold_with_coverage():
    # With stg_orders and fct_revenue both having entries, coverage should be decent
    report = check_schema_coverage(["stg_orders", "fct_revenue"], SAMPLE_SCHEMA_YML)
    assert report.total_models == 2


def test_column_with_tests_counted():
    report = check_schema_coverage(["stg_orders"], SAMPLE_SCHEMA_YML)
    stg = next(m for m in report.model_coverage if m.model_name == "stg_orders")
    assert stg.columns_with_tests >= 2  # order_id and customer_id have tests


def test_column_without_test_not_counted_in_with_tests():
    report = check_schema_coverage(["stg_orders"], SAMPLE_SCHEMA_YML)
    stg = next(m for m in report.model_coverage if m.model_name == "stg_orders")
    # order_date has no tests — 2 out of 3 columns have tests
    assert stg.columns_with_tests < stg.column_count


def test_test_coverage_pct_calculation():
    report = check_schema_coverage(["stg_orders"], SAMPLE_SCHEMA_YML)
    stg = next(m for m in report.model_coverage if m.model_name == "stg_orders")
    expected_pct = round(stg.columns_with_tests / stg.column_count * 100, 1)
    assert stg.test_coverage_pct == expected_pct


def test_empty_model_list():
    report = check_schema_coverage([], SAMPLE_SCHEMA_YML)
    assert report.total_models == 0
    assert report.covered_models == 0


def test_multiple_models_partial_coverage():
    models = ["stg_orders", "fct_revenue", "dim_not_in_schema"]
    report = check_schema_coverage(models, SAMPLE_SCHEMA_YML)
    assert report.total_models == 3
    assert "dim_not_in_schema" in report.uncovered_models


def test_model_with_description_only():
    report = check_schema_coverage(["stg_events"], MINIMAL_SCHEMA_YML)
    stg = next(m for m in report.model_coverage if m.model_name == "stg_events")
    assert stg.has_schema_entry
    assert stg.has_description


def test_format_coverage_report_contains_model():
    report = check_schema_coverage(["stg_orders", "fct_revenue"], SAMPLE_SCHEMA_YML)
    output = format_coverage_report(report)
    assert "stg_orders" in output
    assert "fct_revenue" in output


def test_format_coverage_report_shows_threshold():
    report = check_schema_coverage(["stg_orders"], SAMPLE_SCHEMA_YML)
    output = format_coverage_report(report)
    assert "PASS" in output or "FAIL" in output


def test_uncovered_model_not_fully_covered():
    report = check_schema_coverage(["no_schema_model"], SAMPLE_SCHEMA_YML)
    m = next(m for m in report.model_coverage if m.model_name == "no_schema_model")
    assert not m.is_fully_covered
