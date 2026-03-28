"""Tests for snowflake_optimisation_advisor.cluster_key_analyser"""
import pytest
from snowflake_optimisation_advisor.cluster_key_analyser import (
    analyse_query_for_columns,
    analyse_query_set,
    recommend_cluster_keys,
    format_cluster_key_report,
    ColumnUsageStats,
)


def test_filter_column_detected():
    sql = "SELECT id FROM orders WHERE created_date = '2024-01-01'"
    stats = analyse_query_for_columns(sql)
    assert "created_date" in stats
    assert stats["created_date"].filter_count >= 1


def test_join_column_detected():
    sql = "SELECT o.id FROM orders o JOIN customers c ON o.customer_id = c.id"
    stats = analyse_query_for_columns(sql)
    # At least one join column should be detected
    join_cols = [s for s in stats.values() if s.join_count > 0]
    assert len(join_cols) >= 1


def test_group_by_column_detected():
    sql = "SELECT region, COUNT(*) FROM orders GROUP BY region"
    stats = analyse_query_for_columns(sql)
    assert "region" in stats
    assert stats["region"].group_by_count >= 1


def test_cluster_score_filter_weighted_highest():
    stats = ColumnUsageStats(column_name="event_date", filter_count=5, join_count=1, group_by_count=2)
    assert stats.cluster_score == (5 * 3.0 + 1 * 2.0 + 2 * 1.5)


def test_total_predicate_usage():
    stats = ColumnUsageStats(column_name="col", filter_count=3, join_count=2, group_by_count=1)
    assert stats.total_predicate_usage == 6


def test_recommend_cluster_keys_returns_recommendation():
    queries = [
        "SELECT * FROM sales WHERE sale_date = '2024-01-01'",
        "SELECT * FROM sales WHERE sale_date >= '2024-01-01' AND sale_date < '2024-02-01'",
        "SELECT * FROM sales WHERE sale_date = '2024-02-15'",
    ]
    rec = recommend_cluster_keys("sales", queries)
    assert rec.table_name == "sales"
    assert rec.has_recommendation
    assert len(rec.recommended_keys) >= 1


def test_top_filter_column_is_first_recommendation():
    queries = [
        "SELECT * FROM orders WHERE order_date = '2024-01-01'",
        "SELECT * FROM orders WHERE order_date = '2024-01-02'",
        "SELECT * FROM orders WHERE order_date = '2024-01-03'",
        "SELECT * FROM orders WHERE region = 'UK'",
    ]
    rec = recommend_cluster_keys("orders", queries)
    # order_date appears more frequently in filters
    assert rec.recommended_keys[0] == "order_date"


def test_empty_queries_no_recommendation():
    rec = recommend_cluster_keys("empty_table", [])
    assert not rec.has_recommendation


def test_max_keys_respected():
    queries = [
        "SELECT * FROM t WHERE a = 1 AND b = 2 AND c = 3 AND d = 4 AND e = 5",
    ]
    rec = recommend_cluster_keys("t", queries, max_keys=2)
    assert len(rec.recommended_keys) <= 2


def test_current_cluster_key_preserved_in_result():
    queries = ["SELECT * FROM t WHERE created_at > '2024-01-01'"]
    rec = recommend_cluster_keys("t", queries, current_cluster_key="CLUSTER BY (old_col)")
    assert rec.current_key == "CLUSTER BY (old_col)"


def test_estimated_scan_reduction_non_negative():
    queries = [
        "SELECT * FROM orders WHERE order_date = '2024-01-01'",
        "SELECT * FROM orders WHERE order_date = '2024-01-02'",
    ]
    rec = recommend_cluster_keys("orders", queries)
    assert rec.estimated_scan_reduction_pct >= 0


def test_analyse_query_set_aggregates_counts():
    queries = [
        "SELECT * FROM t WHERE date_col = '2024-01-01'",
        "SELECT * FROM t WHERE date_col = '2024-01-02'",
        "SELECT * FROM t WHERE date_col >= '2024-01-01'",
    ]
    stats = analyse_query_set(queries)
    assert "date_col" in stats
    assert stats["date_col"].filter_count >= 3


def test_format_cluster_key_report():
    queries = ["SELECT * FROM sales WHERE sale_date = '2024-01-01'"]
    rec = recommend_cluster_keys("sales", queries)
    report = format_cluster_key_report([rec])
    assert "sales" in report
    assert "CLUSTER BY" in report or "Recommendation" in report


def test_sql_keywords_not_extracted():
    sql = "SELECT id, name FROM orders WHERE status = 'active'"
    stats = analyse_query_for_columns(sql)
    # SQL keywords like 'from', 'where', 'select' should not appear
    assert "from" not in stats
    assert "where" not in stats
    assert "select" not in stats
