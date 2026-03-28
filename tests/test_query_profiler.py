"""Tests for snowflake_optimisation_advisor.query_profiler"""
import pytest
from snowflake_optimisation_advisor.query_profiler import (
    QueryRecord,
    profile_query,
    profile_query_history,
    parse_query_history_dict,
    get_top_expensive_queries,
    format_profile_report,
)


def make_query(
    query_id="q1",
    sql="SELECT id FROM orders",
    exec_ms=5000,
    bytes_scanned=100_000_000,
    partitions_total=100,
    partitions_scanned=10,
    compilation_ms=100,
) -> QueryRecord:
    return QueryRecord(
        query_id=query_id,
        query_text=sql,
        execution_time_ms=exec_ms,
        bytes_scanned=bytes_scanned,
        partitions_total=partitions_total,
        partitions_scanned=partitions_scanned,
        compilation_time_ms=compilation_ms,
    )


def test_partition_pruning_ratio_good():
    q = make_query(partitions_total=100, partitions_scanned=10)
    assert q.partition_pruning_ratio == pytest.approx(0.9)


def test_partition_pruning_ratio_zero_total():
    q = make_query(partitions_total=0, partitions_scanned=0)
    assert q.partition_pruning_ratio == 0.0


def test_is_full_table_scan_true():
    q = make_query(partitions_total=100, partitions_scanned=95)
    assert q.is_full_table_scan is True


def test_is_full_table_scan_false_with_pruning():
    q = make_query(partitions_total=100, partitions_scanned=20)
    assert q.is_full_table_scan is False


def test_bytes_scanned_gb_conversion():
    q = make_query(bytes_scanned=10 * 1024 ** 3)
    assert q.bytes_scanned_gb == pytest.approx(10.0)


def test_full_scan_large_table_flagged_critical():
    q = make_query(
        sql="SELECT * FROM big_table",
        exec_ms=60000,
        bytes_scanned=5 * 1024 ** 3,  # 5 GB
        partitions_total=1000,
        partitions_scanned=1000,
    )
    profile = profile_query(q)
    codes = [i.code for i in profile.issues]
    assert "QP010" in codes


def test_select_star_flagged():
    q = make_query(sql="SELECT * FROM orders WHERE id = 1")
    profile = profile_query(q)
    codes = [i.code for i in profile.issues]
    assert "QP001" in codes


def test_cartesian_join_flagged():
    q = make_query(sql="SELECT * FROM orders, customers WHERE orders.id > 0")
    profile = profile_query(q)
    codes = [i.code for i in profile.issues]
    assert "QP002" in codes


def test_function_on_filter_column_flagged():
    q = make_query(sql="SELECT id FROM orders WHERE YEAR(created_at) = 2024")
    profile = profile_query(q)
    codes = [i.code for i in profile.issues]
    assert "QP003" in codes


def test_not_in_subquery_flagged():
    q = make_query(sql="SELECT id FROM orders WHERE id NOT IN (SELECT order_id FROM cancelled)")
    profile = profile_query(q)
    codes = [i.code for i in profile.issues]
    assert "QP004" in codes


def test_clean_query_no_issues():
    q = make_query(
        sql="SELECT id, amount FROM orders WHERE created_date BETWEEN '2024-01-01' AND '2024-12-31'",
        partitions_total=100, partitions_scanned=5,
        exec_ms=1000, bytes_scanned=100_000,
    )
    profile = profile_query(q)
    assert len(profile.issues) == 0


def test_optimisation_priority_high_for_critical():
    q = make_query(
        sql="SELECT * FROM big_table",
        exec_ms=60000,
        bytes_scanned=5 * 1024 ** 3,
        partitions_total=1000, partitions_scanned=1000,
    )
    profile = profile_query(q)
    assert profile.optimisation_priority == "HIGH"


def test_parse_query_history_dict():
    raw = [{
        "QUERY_ID": "abc123",
        "QUERY_TEXT": "SELECT * FROM orders",
        "EXECUTION_TIME": "5000",
        "BYTES_SCANNED": "1000000",
        "ROWS_PRODUCED": "100",
        "PARTITIONS_TOTAL": "50",
        "PARTITIONS_SCANNED": "10",
        "WAREHOUSE_NAME": "COMPUTE_WH",
        "USER_NAME": "analyst",
        "QUERY_TYPE": "SELECT",
        "COMPILATION_TIME": "200",
    }]
    records = parse_query_history_dict(raw)
    assert len(records) == 1
    assert records[0].query_id == "abc123"
    assert records[0].execution_time_ms == 5000


def test_get_top_expensive_queries():
    queries = [make_query(f"q{i}", exec_ms=i * 1000) for i in range(1, 6)]
    profiles = profile_query_history(queries)
    top3 = get_top_expensive_queries(profiles, n=3)
    assert len(top3) == 3
    # Should be sorted by execution time descending
    assert top3[0].query.execution_time_ms >= top3[1].query.execution_time_ms


def test_format_profile_report_not_empty():
    q = make_query(sql="SELECT * FROM t WHERE YEAR(date_col) = 2024", partitions_total=100, partitions_scanned=100, bytes_scanned=2 * 1024 ** 3)
    profile = profile_query(q)
    report = format_profile_report([profile])
    assert "Query" in report
    assert len(report) > 50
