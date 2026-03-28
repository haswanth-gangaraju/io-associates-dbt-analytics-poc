"""
cluster_key_analyser.py
Analyses table scan patterns and recommends Snowflake clustering keys
based on query filter and join column usage patterns.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple


@dataclass
class ColumnUsageStats:
    column_name: str
    filter_count: int = 0
    join_count: int = 0
    group_by_count: int = 0
    order_by_count: int = 0
    select_only_count: int = 0

    @property
    def total_predicate_usage(self) -> int:
        return self.filter_count + self.join_count + self.group_by_count

    @property
    def cluster_score(self) -> float:
        """Higher score = better cluster key candidate."""
        return (
            self.filter_count * 3.0
            + self.join_count * 2.0
            + self.group_by_count * 1.5
            + self.order_by_count * 1.0
        )


@dataclass
class ClusterKeyRecommendation:
    table_name: str
    recommended_keys: List[str]
    score: float
    rationale: str
    current_key: Optional[str] = None
    estimated_scan_reduction_pct: float = 0.0

    @property
    def has_recommendation(self) -> bool:
        return len(self.recommended_keys) > 0


# SQL clause patterns
_WHERE_PATTERN = re.compile(
    r"\bWHERE\b(.*?)(?:\bGROUP\s+BY\b|\bORDER\s+BY\b|\bHAVING\b|\bLIMIT\b|;|$)",
    re.IGNORECASE | re.DOTALL,
)
_JOIN_ON_PATTERN = re.compile(
    r"\bON\b\s+(.*?)(?:\bWHERE\b|\bGROUP\s+BY\b|\bORDER\s+BY\b|\bJOIN\b|$)",
    re.IGNORECASE | re.DOTALL,
)
_GROUP_BY_PATTERN = re.compile(
    r"\bGROUP\s+BY\b(.*?)(?:\bHAVING\b|\bORDER\s+BY\b|\bLIMIT\b|;|$)",
    re.IGNORECASE | re.DOTALL,
)
_ORDER_BY_PATTERN = re.compile(
    r"\bORDER\s+BY\b(.*?)(?:\bLIMIT\b|;|$)",
    re.IGNORECASE | re.DOTALL,
)
_COLUMN_NAME_PATTERN = re.compile(
    r"(?:\b[a-zA-Z_][a-zA-Z0-9_]*\.)?([a-zA-Z_][a-zA-Z0-9_]*)\s*(?:=|<|>|<=|>=|!=|IN\b|BETWEEN\b|LIKE\b|IS\b)",
    re.IGNORECASE,
)
_IDENTIFIER_PATTERN = re.compile(r"\b([a-zA-Z_][a-zA-Z0-9_]*)\b")


def _extract_columns_from_clause(clause: str) -> List[str]:
    """Extract column names from a SQL clause."""
    # Remove string literals
    clause = re.sub(r"'[^']*'", "?", clause)
    clause = re.sub(r'"[^"]*"', "?", clause)
    # Remove numeric values
    clause = re.sub(r"\b\d+(\.\d+)?\b", "?", clause)
    cols = []
    for m in _COLUMN_NAME_PATTERN.finditer(clause):
        col = m.group(1).lower()
        # Filter out SQL keywords
        if col not in _SQL_KEYWORDS:
            cols.append(col)
    return cols


def _extract_simple_identifiers(clause: str) -> List[str]:
    """Extract bare identifiers from ORDER BY / GROUP BY clauses."""
    clause = re.sub(r"'[^']*'", "", clause)
    ids = []
    for m in _IDENTIFIER_PATTERN.finditer(clause):
        col = m.group(1).lower()
        if col not in _SQL_KEYWORDS and not col.isdigit():
            ids.append(col)
    return ids


_SQL_KEYWORDS = {
    "select", "from", "where", "join", "inner", "outer", "left", "right", "full",
    "on", "group", "by", "order", "having", "limit", "offset", "union", "all",
    "distinct", "as", "and", "or", "not", "in", "is", "null", "between", "like",
    "case", "when", "then", "else", "end", "with", "cte", "insert", "update",
    "delete", "create", "table", "view", "true", "false", "asc", "desc",
    "count", "sum", "avg", "min", "max", "coalesce", "nvl", "cast", "date",
    "timestamp", "varchar", "number", "integer", "float", "boolean",
}


def analyse_query_for_columns(sql: str) -> Dict[str, ColumnUsageStats]:
    """Parse a SQL query and return column usage statistics."""
    stats: Dict[str, ColumnUsageStats] = {}

    def get_or_create(col: str) -> ColumnUsageStats:
        if col not in stats:
            stats[col] = ColumnUsageStats(column_name=col)
        return stats[col]

    # WHERE clause filters
    for m in _WHERE_PATTERN.finditer(sql):
        for col in _extract_columns_from_clause(m.group(1)):
            get_or_create(col).filter_count += 1

    # JOIN ON conditions
    for m in _JOIN_ON_PATTERN.finditer(sql):
        for col in _extract_columns_from_clause(m.group(1)):
            get_or_create(col).join_count += 1

    # GROUP BY columns
    for m in _GROUP_BY_PATTERN.finditer(sql):
        for col in _extract_simple_identifiers(m.group(1)):
            get_or_create(col).group_by_count += 1

    # ORDER BY columns
    for m in _ORDER_BY_PATTERN.finditer(sql):
        for col in _extract_simple_identifiers(m.group(1)):
            get_or_create(col).order_by_count += 1

    return stats


def analyse_query_set(queries: List[str]) -> Dict[str, ColumnUsageStats]:
    """Aggregate column usage stats across multiple queries."""
    combined: Dict[str, ColumnUsageStats] = {}
    for sql in queries:
        result = analyse_query_for_columns(sql)
        for col, stats in result.items():
            if col not in combined:
                combined[col] = ColumnUsageStats(column_name=col)
            combined[col].filter_count += stats.filter_count
            combined[col].join_count += stats.join_count
            combined[col].group_by_count += stats.group_by_count
            combined[col].order_by_count += stats.order_by_count

    return combined


def recommend_cluster_keys(
    table_name: str,
    queries: List[str],
    max_keys: int = 4,
    current_cluster_key: Optional[str] = None,
) -> ClusterKeyRecommendation:
    """
    Recommend clustering keys for a Snowflake table based on query patterns.

    Args:
        table_name: Name of the Snowflake table
        queries: List of SQL queries that scan this table
        max_keys: Maximum number of clustering key columns to recommend
        current_cluster_key: Existing cluster key expression if any

    Returns:
        ClusterKeyRecommendation with prioritised key list and rationale
    """
    if not queries:
        return ClusterKeyRecommendation(
            table_name=table_name,
            recommended_keys=[],
            score=0.0,
            rationale="No queries provided for analysis.",
            current_key=current_cluster_key,
        )

    column_stats = analyse_query_set(queries)

    if not column_stats:
        return ClusterKeyRecommendation(
            table_name=table_name,
            recommended_keys=[],
            score=0.0,
            rationale="No filterable columns detected in query set.",
            current_key=current_cluster_key,
        )

    # Rank by cluster score
    ranked = sorted(
        column_stats.values(),
        key=lambda s: s.cluster_score,
        reverse=True,
    )

    # Take top candidates with minimum usage threshold
    top_keys = [
        s.column_name
        for s in ranked
        if s.total_predicate_usage >= 1
    ][:max_keys]

    if not top_keys:
        return ClusterKeyRecommendation(
            table_name=table_name,
            recommended_keys=[],
            score=0.0,
            rationale="No columns with sufficient predicate usage found.",
            current_key=current_cluster_key,
        )

    top_score = ranked[0].cluster_score if ranked else 0.0

    rationale_parts = []
    for s in ranked[:max_keys]:
        if s.cluster_score > 0:
            rationale_parts.append(
                f"'{s.column_name}' (filter:{s.filter_count}, join:{s.join_count}, "
                f"group_by:{s.group_by_count}, score:{s.cluster_score:.1f})"
            )

    # Estimate scan reduction (heuristic: more filter usage = more partition pruning)
    top_filter_usage = ranked[0].filter_count if ranked else 0
    estimated_reduction = min(90.0, top_filter_usage * 15.0)

    return ClusterKeyRecommendation(
        table_name=table_name,
        recommended_keys=top_keys,
        score=top_score,
        rationale=f"Recommended based on predicate usage analysis: {'; '.join(rationale_parts)}",
        current_key=current_cluster_key,
        estimated_scan_reduction_pct=estimated_reduction,
    )


def format_cluster_key_report(recommendations: List[ClusterKeyRecommendation]) -> str:
    lines = ["=== Snowflake Cluster Key Recommendations ==="]
    for rec in recommendations:
        lines.append(f"\nTable: {rec.table_name}")
        lines.append(f"  Current key:      {rec.current_key or 'NONE'}")
        if rec.has_recommendation:
            lines.append(f"  Recommended keys: CLUSTER BY ({', '.join(rec.recommended_keys)})")
            lines.append(f"  Est. scan reduction: ~{rec.estimated_scan_reduction_pct:.0f}%")
        else:
            lines.append("  Recommendation:   No clustering recommended (low query selectivity)")
        lines.append(f"  Rationale: {rec.rationale}")
    return "\n".join(lines)
