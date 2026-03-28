"""Tests for dbt_model_quality_engine.model_validator"""
import pytest
from dbt_model_quality_engine.model_validator import (
    validate_model,
    format_validation_report,
    ValidationIssue,
    ModelValidationResult,
)


# ── Naming convention tests ──────────────────────────────────────────────────

def test_valid_model_name_stg_prefix():
    result = validate_model("stg_orders", "SELECT {{ ref('raw_orders') }}")
    naming_errors = [i for i in result.issues if i.code == "E001"]
    assert len(naming_errors) == 0


def test_valid_model_name_fct_prefix():
    result = validate_model("fct_revenue", "SELECT id FROM {{ ref('stg_revenue') }}")
    naming_errors = [i for i in result.issues if i.code == "E001"]
    assert len(naming_errors) == 0


def test_valid_model_name_dim_prefix():
    result = validate_model("dim_customers", "SELECT * FROM {{ ref('stg_customers') }}")
    assert not any(i.code == "E001" for i in result.issues)


def test_invalid_model_name_camel_case():
    result = validate_model("StagingOrders", "SELECT 1")
    e001 = [i for i in result.issues if i.code == "E001"]
    assert len(e001) == 1
    assert e001[0].severity == "error"


def test_missing_layer_prefix_warning():
    result = validate_model("orders_final", "SELECT id FROM {{ ref('stg_orders') }}")
    w003 = [i for i in result.issues if i.code == "W003"]
    assert len(w003) == 1
    assert w003[0].severity == "warning"


def test_int_prefix_no_warning():
    result = validate_model("int_order_items", "SELECT id FROM {{ ref('stg_items') }}")
    assert not any(i.code == "W003" for i in result.issues)


def test_rpt_prefix_no_warning():
    result = validate_model("rpt_daily_sales", "SELECT id FROM {{ ref('fct_sales') }}")
    assert not any(i.code == "W003" for i in result.issues)


# ── ref() syntax tests ────────────────────────────────────────────────────────

def test_valid_ref_double_quotes():
    sql = 'SELECT id FROM {{ ref("stg_orders") }}'
    result = validate_model("fct_orders", sql)
    assert not any(i.code == "E002" for i in result.issues)


def test_valid_ref_single_quotes():
    sql = "SELECT id FROM {{ ref('stg_orders') }}"
    result = validate_model("fct_orders", sql)
    assert not any(i.code == "E002" for i in result.issues)


def test_invalid_ref_no_quotes():
    sql = "SELECT id FROM {{ ref(stg_orders) }}"
    result = validate_model("fct_orders", sql)
    e002 = [i for i in result.issues if i.code == "E002"]
    assert len(e002) == 1


def test_multiple_ref_calls_valid():
    sql = """
    WITH orders AS (SELECT * FROM {{ ref('stg_orders') }}),
         customers AS (SELECT * FROM {{ ref('stg_customers') }})
    SELECT o.id, c.name FROM orders o JOIN customers c ON o.customer_id = c.id
    """
    result = validate_model("int_order_customers", sql)
    assert not any(i.code == "E002" for i in result.issues)


# ── source() syntax tests ─────────────────────────────────────────────────────

def test_valid_source_two_args():
    sql = "SELECT * FROM {{ source('raw', 'orders') }}"
    result = validate_model("stg_orders", sql)
    assert not any(i.code == "E003" for i in result.issues)


def test_invalid_source_one_arg():
    sql = "SELECT * FROM {{ source('raw') }}"
    result = validate_model("stg_orders", sql)
    e003 = [i for i in result.issues if i.code == "E003"]
    assert len(e003) == 1
    assert e003[0].severity == "error"


# ── Hardcoded table reference tests ───────────────────────────────────────────

def test_hardcoded_table_ref_warning():
    sql = "SELECT id FROM raw.public.orders WHERE created_at > '2024-01-01'"
    result = validate_model("stg_orders", sql)
    w001 = [i for i in result.issues if i.code == "W001"]
    assert len(w001) >= 1


def test_no_false_positive_information_schema():
    sql = "SELECT * FROM information_schema.columns"
    result = validate_model("stg_orders", sql)
    w001 = [i for i in result.issues if i.code == "W001"]
    assert len(w001) == 0


# ── SELECT * tests ────────────────────────────────────────────────────────────

def test_select_star_warning():
    sql = "SELECT * FROM {{ ref('stg_orders') }}"
    result = validate_model("fct_orders", sql)
    w002 = [i for i in result.issues if i.code == "W002"]
    assert len(w002) == 1


def test_no_select_star_no_warning():
    sql = "SELECT id, created_at, amount FROM {{ ref('stg_orders') }}"
    result = validate_model("fct_orders", sql)
    w002 = [i for i in result.issues if i.code == "W002"]
    assert len(w002) == 0


# ── CTE structure tests ───────────────────────────────────────────────────────

def test_cte_structure_no_warning():
    sql = """
    WITH base AS (SELECT id FROM {{ ref('stg_orders') }})
    SELECT id FROM base
    """
    result = validate_model("int_orders", sql)
    assert not any(i.code == "W004" for i in result.issues)


def test_inline_subquery_warning():
    sql = "SELECT id FROM (SELECT id FROM {{ ref('stg_orders') }}) AS sub"
    result = validate_model("int_orders", sql)
    w004 = [i for i in result.issues if i.code == "W004"]
    assert len(w004) == 1


# ── is_valid / severity aggregation tests ────────────────────────────────────

def test_model_with_errors_is_not_valid():
    result = validate_model("BadModelName", "SELECT {{ ref(stg_orders) }}")
    assert not result.is_valid


def test_model_with_only_warnings_is_valid():
    sql = "SELECT * FROM {{ ref('stg_orders') }}"
    result = validate_model("int_orders", sql)
    assert result.is_valid  # warnings only, no errors


def test_error_count():
    result = validate_model("BadModel", "SELECT {{ ref(missing_quotes) }} FROM raw.db.table")
    assert result.error_count >= 1


def test_warning_count():
    sql = "SELECT * FROM {{ ref('stg_orders') }}"
    result = validate_model("int_orders_plain", sql)
    assert result.warning_count >= 1


# ── Report formatting tests ───────────────────────────────────────────────────

def test_format_report_contains_model_name():
    result = validate_model("stg_test_model", "SELECT id FROM {{ ref('raw_table') }}")
    report = format_validation_report([result])
    assert "stg_test_model" in report


def test_format_report_shows_pass():
    result = validate_model("stg_clean_model", "SELECT id FROM {{ ref('stg_source') }}")
    report = format_validation_report([result])
    assert "PASS" in report or "WARN" in report  # clean model with no errors


def test_format_report_shows_fail():
    result = validate_model("BadModel", "SELECT {{ ref(no_quotes) }}")
    report = format_validation_report([result])
    assert "FAIL" in report


def test_format_report_multiple_models():
    results = [
        validate_model("stg_model_a", "SELECT id FROM {{ ref('raw_a') }}"),
        validate_model("dim_model_b", "SELECT id FROM {{ ref('stg_b') }}"),
    ]
    report = format_validation_report(results)
    assert "stg_model_a" in report
    assert "dim_model_b" in report
    assert "Summary" in report
