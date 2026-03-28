"""Tests for analytics_pipeline_orchestrator.freshness_monitor"""
import pytest
from datetime import datetime, timedelta
from analytics_pipeline_orchestrator.freshness_monitor import (
    FreshnessThreshold,
    FreshnessStatus,
    check_source_freshness,
    run_freshness_checks,
    format_freshness_report,
    parse_dbt_freshness_json,
)


def make_threshold(source="raw", table="orders", warn_h=24.0, error_h=48.0):
    return FreshnessThreshold(
        source_name=source,
        table_name=table,
        warn_after_hours=warn_h,
        error_after_hours=error_h,
    )


def utcnow():
    return datetime(2024, 6, 1, 12, 0, 0)


def test_fresh_data_passes():
    threshold = make_threshold(warn_h=24, error_h=48)
    loaded_at = utcnow() - timedelta(hours=1)
    result = check_source_freshness("raw", "orders", loaded_at, threshold, checked_at=utcnow())
    assert result.status == FreshnessStatus.FRESH


def test_data_within_warn_threshold_is_fresh():
    threshold = make_threshold(warn_h=24, error_h=48)
    loaded_at = utcnow() - timedelta(hours=12)
    result = check_source_freshness("raw", "orders", loaded_at, threshold, checked_at=utcnow())
    assert result.status == FreshnessStatus.FRESH


def test_data_beyond_warn_is_warned():
    threshold = make_threshold(warn_h=24, error_h=48)
    loaded_at = utcnow() - timedelta(hours=30)
    result = check_source_freshness("raw", "orders", loaded_at, threshold, checked_at=utcnow())
    assert result.status == FreshnessStatus.WARN


def test_data_beyond_error_threshold_is_error():
    threshold = make_threshold(warn_h=24, error_h=48)
    loaded_at = utcnow() - timedelta(hours=60)
    result = check_source_freshness("raw", "orders", loaded_at, threshold, checked_at=utcnow())
    assert result.status == FreshnessStatus.ERROR


def test_none_loaded_at_is_unknown():
    threshold = make_threshold()
    result = check_source_freshness("raw", "orders", None, threshold, checked_at=utcnow())
    assert result.status == FreshnessStatus.UNKNOWN


def test_requires_immediate_action_on_error():
    threshold = make_threshold(error_h=1)
    loaded_at = utcnow() - timedelta(hours=5)
    result = check_source_freshness("raw", "orders", loaded_at, threshold, checked_at=utcnow())
    assert result.requires_immediate_action is True


def test_fresh_does_not_require_action():
    threshold = make_threshold()
    loaded_at = utcnow() - timedelta(hours=1)
    result = check_source_freshness("raw", "orders", loaded_at, threshold, checked_at=utcnow())
    assert result.requires_immediate_action is False


def test_age_hours_calculated_correctly():
    threshold = make_threshold()
    loaded_at = utcnow() - timedelta(hours=6)
    result = check_source_freshness("raw", "orders", loaded_at, threshold, checked_at=utcnow())
    assert result.age_hours == pytest.approx(6.0)


def test_run_freshness_checks_multiple_sources():
    base = utcnow()
    tables = [
        {"source_name": "raw", "table_name": "orders", "loaded_at": base - timedelta(hours=1), "warn_after_hours": 24, "error_after_hours": 48},
        {"source_name": "raw", "table_name": "customers", "loaded_at": base - timedelta(hours=30), "warn_after_hours": 24, "error_after_hours": 48},
        {"source_name": "raw", "table_name": "events", "loaded_at": None, "warn_after_hours": 12, "error_after_hours": 24},
    ]
    report = run_freshness_checks(tables, checked_at=base)
    assert report.fresh_count == 1
    assert report.warn_count == 1
    assert report.unknown_count == 1


def test_overall_status_fresh_when_all_fresh():
    base = utcnow()
    tables = [
        {"source_name": "raw", "table_name": "t1", "loaded_at": base - timedelta(hours=1), "warn_after_hours": 24, "error_after_hours": 48},
        {"source_name": "raw", "table_name": "t2", "loaded_at": base - timedelta(hours=2), "warn_after_hours": 24, "error_after_hours": 48},
    ]
    report = run_freshness_checks(tables, checked_at=base)
    assert report.overall_status == FreshnessStatus.FRESH


def test_overall_status_error_when_any_error():
    base = utcnow()
    tables = [
        {"source_name": "raw", "table_name": "t1", "loaded_at": base - timedelta(hours=1), "warn_after_hours": 24, "error_after_hours": 48},
        {"source_name": "raw", "table_name": "t2", "loaded_at": base - timedelta(hours=72), "warn_after_hours": 24, "error_after_hours": 48},
    ]
    report = run_freshness_checks(tables, checked_at=base)
    assert report.overall_status == FreshnessStatus.ERROR


def test_stale_sources_listed():
    base = utcnow()
    tables = [
        {"source_name": "raw", "table_name": "fresh_table", "loaded_at": base - timedelta(hours=1), "warn_after_hours": 24, "error_after_hours": 48},
        {"source_name": "raw", "table_name": "stale_table", "loaded_at": base - timedelta(hours=36), "warn_after_hours": 24, "error_after_hours": 48},
    ]
    report = run_freshness_checks(tables, checked_at=base)
    stale_names = [r.table_name for r in report.stale_sources]
    assert "stale_table" in stale_names
    assert "fresh_table" not in stale_names


def test_format_freshness_report_contains_source_names():
    base = utcnow()
    tables = [
        {"source_name": "raw", "table_name": "orders", "loaded_at": base - timedelta(hours=1), "warn_after_hours": 24, "error_after_hours": 48},
    ]
    report = run_freshness_checks(tables, checked_at=base)
    output = format_freshness_report(report)
    assert "orders" in output
    assert "FRESH" in output or "WARN" in output or "ERROR" in output


def test_threshold_warn_error_seconds():
    threshold = make_threshold(warn_h=2, error_h=6)
    assert threshold.warn_after_seconds == 7200
    assert threshold.error_after_seconds == 21600


def test_is_stale_for_warn_and_error():
    threshold = make_threshold(warn_h=1, error_h=3)
    warn_result = check_source_freshness("raw", "t", utcnow() - timedelta(hours=2), threshold, checked_at=utcnow())
    error_result = check_source_freshness("raw", "t", utcnow() - timedelta(hours=5), threshold, checked_at=utcnow())
    assert warn_result.is_stale is True
    assert error_result.is_stale is True
