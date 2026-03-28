"""
query_profiler.py
Parses Snowflake query_history records, flags full-table scans, identifies
expensive patterns, and surfaces optimisation opportunities.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import List, Optional, Dict, Any


@dataclass
class QueryRecord:
    query_id: str
    query_text: str
    start_time: Optional[datetime] = None
    end_time: Optional[datetime] = None
    execution_time_ms: int = 0
    bytes_scanned: int = 0
    rows_produced: int = 0
    partitions_total: int = 0
    partitions_scanned: int = 0
    warehouse_name: str = ""
    user_name: str = ""
    database_name: str = ""
    schema_name: str = ""
    query_type: str = "SELECT"
    compilation_time_ms: int = 0

    @property
    def partition_pruning_ratio(self) -> float:
        """Fraction of partitions pruned (1.0 = all pruned, 0.0 = full scan)."""
        if self.partitions_total == 0:
            return 0.0
        return 1.0 - (self.partitions_scanned / self.partitions_total)

    @property
    def is_full_table_scan(self) -> bool:
        if self.partitions_total == 0:
            return False
        return self.partitions_scanned >= self.partitions_total * 0.9

    @property
    def bytes_scanned_gb(self) -> float:
        return self.bytes_scanned / (1024 ** 3)

    @property
    def total_duration_ms(self) -> int:
        return self.execution_time_ms + self.compilation_time_ms


@dataclass
class QueryIssue:
    code: str
    severity: str  # "critical" | "warning" | "info"
    description: str
    recommendation: str


@dataclass
class QueryProfile:
    query: QueryRecord
    issues: List[QueryIssue] = field(default_factory=list)

    @property
    def has_critical_issues(self) -> bool:
        return any(i.severity == "critical" for i in self.issues)

    @property
    def issue_count(self) -> int:
        return len(self.issues)

    @property
    def optimisation_priority(self) -> str:
        if self.has_critical_issues:
            return "HIGH"
        if any(i.severity == "warning" for i in self.issues):
            return "MEDIUM"
        return "LOW"


# SQL Anti-pattern detectors
_SELECT_STAR_RE = re.compile(r"\bSELECT\s+\*\s*(?:FROM|,|\s|$)", re.IGNORECASE)
_CARTESIAN_JOIN_RE = re.compile(r"\bFROM\s+\w+\s*,\s*\w+", re.IGNORECASE)
_FUNCTIONS_ON_FILTER_RE = re.compile(
    r"\bWHERE\b.*?\b(?:YEAR|MONTH|DAY|TO_DATE|DATE_TRUNC|CAST|CONVERT)\s*\(",
    re.IGNORECASE | re.DOTALL,
)
_NOT_IN_SUBQUERY_RE = re.compile(
    r"\bNOT\s+IN\s*\(\s*SELECT\b",
    re.IGNORECASE,
)
_DISTINCT_HEAVY_RE = re.compile(
    r"\bSELECT\s+DISTINCT\b.*?\bFROM\b.*?\bJOIN\b",
    re.IGNORECASE | re.DOTALL,
)


def _detect_sql_antipatterns(sql: str) -> List[QueryIssue]:
    issues = []

    if _SELECT_STAR_RE.search(sql):
        issues.append(QueryIssue(
            code="QP001",
            severity="warning",
            description="SELECT * usage — all columns projected unnecessarily.",
            recommendation="Specify only required columns to reduce data transfer and compilation overhead.",
        ))

    if _CARTESIAN_JOIN_RE.search(sql):
        issues.append(QueryIssue(
            code="QP002",
            severity="critical",
            description="Implicit Cartesian JOIN detected (comma-separated tables in FROM clause).",
            recommendation="Replace comma-separated table references with explicit JOIN ... ON syntax.",
        ))

    if _FUNCTIONS_ON_FILTER_RE.search(sql):
        issues.append(QueryIssue(
            code="QP003",
            severity="warning",
            description="Function applied to filter column in WHERE clause — prevents partition pruning.",
            recommendation="Rewrite predicate to avoid wrapping the filter column in a function. "
                           "E.g. use BETWEEN date ranges instead of YEAR(date_col) = 2024.",
        ))

    if _NOT_IN_SUBQUERY_RE.search(sql):
        issues.append(QueryIssue(
            code="QP004",
            severity="warning",
            description="NOT IN with subquery — can produce unexpected results with NULLs and is often slower.",
            recommendation="Replace NOT IN (SELECT ...) with NOT EXISTS or LEFT JOIN ... WHERE IS NULL pattern.",
        ))

    if _DISTINCT_HEAVY_RE.search(sql):
        issues.append(QueryIssue(
            code="QP005",
            severity="info",
            description="SELECT DISTINCT used with JOIN — may indicate upstream data quality issue or duplicated rows.",
            recommendation="Investigate whether DISTINCT is required or if deduplication should happen in a staging model.",
        ))

    return issues


def _detect_scan_issues(query: QueryRecord) -> List[QueryIssue]:
    issues = []

    if query.is_full_table_scan and query.bytes_scanned_gb > 1.0:
        issues.append(QueryIssue(
            code="QP010",
            severity="critical",
            description=f"Full table scan: {query.partitions_scanned}/{query.partitions_total} partitions scanned, "
                        f"{query.bytes_scanned_gb:.2f} GB read.",
            recommendation="Add clustering keys on filter columns to enable micro-partition pruning. "
                           "Review WHERE clause predicates for selectivity.",
        ))
    elif query.is_full_table_scan:
        issues.append(QueryIssue(
            code="QP011",
            severity="warning",
            description=f"Full table scan detected on small table ({query.bytes_scanned_gb:.3f} GB).",
            recommendation="Consider adding clustering keys if this table grows significantly.",
        ))

    if query.partition_pruning_ratio < 0.5 and query.partitions_total > 100:
        issues.append(QueryIssue(
            code="QP012",
            severity="warning",
            description=f"Low partition pruning ratio: {query.partition_pruning_ratio:.1%} pruned. "
                        f"Scanning {query.partitions_scanned} of {query.partitions_total} partitions.",
            recommendation="Improve filter selectivity or add clustering keys matching query predicates.",
        ))

    if query.execution_time_ms > 300_000:  # >5 minutes
        issues.append(QueryIssue(
            code="QP013",
            severity="critical",
            description=f"Very long execution: {query.execution_time_ms / 1000:.0f}s. "
                        "May indicate insufficient warehouse size or unoptimised query.",
            recommendation="Review query plan, consider increasing warehouse size temporarily, "
                           "or refactor into incremental materialised model.",
        ))
    elif query.execution_time_ms > 60_000:  # >1 minute
        issues.append(QueryIssue(
            code="QP014",
            severity="warning",
            description=f"Long execution time: {query.execution_time_ms / 1000:.0f}s.",
            recommendation="Review partition pruning, materialisation strategy, and join logic.",
        ))

    if query.compilation_time_ms > query.execution_time_ms * 0.5 and query.compilation_time_ms > 5000:
        issues.append(QueryIssue(
            code="QP015",
            severity="info",
            description=f"High compilation time relative to execution: "
                        f"compile={query.compilation_time_ms}ms vs exec={query.execution_time_ms}ms.",
            recommendation="Consider query result caching or persistent derived tables for repeated complex queries.",
        ))

    return issues


def profile_query(query: QueryRecord) -> QueryProfile:
    """Profile a single query record for performance issues."""
    profile = QueryProfile(query=query)
    profile.issues.extend(_detect_sql_antipatterns(query.query_text))
    profile.issues.extend(_detect_scan_issues(query))
    return profile


def profile_query_history(records: List[QueryRecord]) -> List[QueryProfile]:
    """Profile a list of query history records."""
    return [profile_query(r) for r in records]


def parse_query_history_dict(records: List[Dict[str, Any]]) -> List[QueryRecord]:
    """
    Parse a list of dicts (as returned from Snowflake query_history view) into QueryRecord objects.
    """
    result = []
    for r in records:
        record = QueryRecord(
            query_id=r.get("QUERY_ID", r.get("query_id", "")),
            query_text=r.get("QUERY_TEXT", r.get("query_text", "")),
            execution_time_ms=int(r.get("EXECUTION_TIME", r.get("execution_time", 0))),
            bytes_scanned=int(r.get("BYTES_SCANNED", r.get("bytes_scanned", 0))),
            rows_produced=int(r.get("ROWS_PRODUCED", r.get("rows_produced", 0))),
            partitions_total=int(r.get("PARTITIONS_TOTAL", r.get("partitions_total", 0))),
            partitions_scanned=int(r.get("PARTITIONS_SCANNED", r.get("partitions_scanned", 0))),
            warehouse_name=r.get("WAREHOUSE_NAME", r.get("warehouse_name", "")),
            user_name=r.get("USER_NAME", r.get("user_name", "")),
            database_name=r.get("DATABASE_NAME", r.get("database_name", "")),
            schema_name=r.get("SCHEMA_NAME", r.get("schema_name", "")),
            query_type=r.get("QUERY_TYPE", r.get("query_type", "SELECT")),
            compilation_time_ms=int(r.get("COMPILATION_TIME", r.get("compilation_time", 0))),
        )
        result.append(record)
    return result


def get_top_expensive_queries(
    profiles: List[QueryProfile],
    n: int = 10,
    sort_by: str = "execution_time",
) -> List[QueryProfile]:
    """Return top N most expensive query profiles."""
    if sort_by == "bytes_scanned":
        key = lambda p: p.query.bytes_scanned
    elif sort_by == "issue_count":
        key = lambda p: p.issue_count
    else:
        key = lambda p: p.query.execution_time_ms

    return sorted(profiles, key=key, reverse=True)[:n]


def format_profile_report(profiles: List[QueryProfile]) -> str:
    lines = ["=== Snowflake Query Profiler Report ==="]
    critical = sum(1 for p in profiles if p.has_critical_issues)
    lines.append(f"Queries analysed: {len(profiles)} | Critical issues: {critical}")
    for i, p in enumerate(profiles, 1):
        q = p.query
        lines.append(
            f"\n[{i}] Query {q.query_id[:16]}... | Priority: {p.optimisation_priority} | "
            f"Exec: {q.execution_time_ms}ms | Scanned: {q.bytes_scanned_gb:.2f}GB | "
            f"Partitions: {q.partitions_scanned}/{q.partitions_total}"
        )
        for issue in p.issues:
            lines.append(f"   [{issue.severity.upper()}] {issue.code}: {issue.description}")
            lines.append(f"   → {issue.recommendation}")
    return "\n".join(lines)
