"""
incremental_strategy_selector.py
Selects the optimal dbt incremental strategy for each model type
based on model characteristics, data volume, and update patterns.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import List, Optional


class IncrementalStrategy(str, Enum):
    APPEND = "append"
    DELETE_INSERT = "delete+insert"
    MERGE = "merge"
    INSERT_OVERWRITE = "insert_overwrite"


class ModelUpdatePattern(str, Enum):
    APPEND_ONLY = "append_only"          # New rows only, no updates
    LATE_ARRIVING_DATA = "late_arriving"  # New rows may arrive for past periods
    UPSERT = "upsert"                    # New rows + updates to existing rows
    SCD_TYPE_2 = "scd_type_2"           # Slowly changing dimensions
    FULL_REPLACE = "full_replace"        # Always replace all data


@dataclass
class ModelProfile:
    model_name: str
    layer: str  # staging | intermediate | mart
    row_count_estimate: int
    daily_new_rows_estimate: int
    has_unique_key: bool
    update_pattern: ModelUpdatePattern
    has_timestamp_column: bool
    timestamp_column: Optional[str] = None
    partition_column: Optional[str] = None
    warehouse_target: str = "SNOWFLAKE"
    late_arriving_window_days: int = 0


@dataclass
class IncrementalStrategyRecommendation:
    model_name: str
    strategy: IncrementalStrategy
    unique_key: Optional[str]
    incremental_predicates: List[str]
    on_schema_change: str
    rationale: str
    dbt_config_snippet: str
    full_refresh_recommended: bool = False
    full_refresh_reason: str = ""

    @property
    def is_merge_strategy(self) -> bool:
        return self.strategy == IncrementalStrategy.MERGE

    @property
    def is_simple_append(self) -> bool:
        return self.strategy == IncrementalStrategy.APPEND


def _build_dbt_config(
    strategy: IncrementalStrategy,
    unique_key: Optional[str],
    on_schema_change: str,
    predicates: List[str],
) -> str:
    lines = ["{{", "  config(", f"    materialized='incremental',", f"    incremental_strategy='{strategy.value}',"]
    if unique_key:
        lines.append(f"    unique_key='{unique_key}',")
    if predicates:
        pred_str = "['" + "', '".join(predicates) + "']"
        lines.append(f"    incremental_predicates={pred_str},")
    lines.append(f"    on_schema_change='{on_schema_change}',")
    lines.append("  )")
    lines.append("}}")
    return "\n".join(lines)


def select_incremental_strategy(profile: ModelProfile) -> IncrementalStrategyRecommendation:
    """
    Select the optimal dbt incremental strategy for a model based on its profile.
    """
    strategy: IncrementalStrategy
    unique_key: Optional[str] = None
    predicates: List[str] = []
    on_schema_change = "fail"  # Conservative default
    rationale_parts: List[str] = []
    full_refresh_recommended = False
    full_refresh_reason = ""

    # Small models — full refresh is cheaper than incremental overhead
    if profile.row_count_estimate < 100_000 and profile.daily_new_rows_estimate < 10_000:
        full_refresh_recommended = True
        full_refresh_reason = (
            f"Model has {profile.row_count_estimate:,} estimated rows — "
            "full refresh is cheaper than incremental processing overhead at this scale."
        )
        strategy = IncrementalStrategy.MERGE  # Fall through to a sensible default
        rationale_parts.append("Small table: consider full_refresh=true in config")

    if profile.update_pattern == ModelUpdatePattern.APPEND_ONLY:
        strategy = IncrementalStrategy.APPEND
        if profile.has_timestamp_column and profile.timestamp_column:
            predicates = [
                f"DBT_INTERNAL_DEST.{profile.timestamp_column} >= (SELECT MAX({profile.timestamp_column}) FROM {{{{ this }}}})"
            ]
        rationale_parts.append("Append-only pattern: new rows only, no updates — append strategy minimises overhead")
        on_schema_change = "append_new_columns"

    elif profile.update_pattern == ModelUpdatePattern.LATE_ARRIVING_DATA:
        strategy = IncrementalStrategy.DELETE_INSERT
        if profile.has_timestamp_column and profile.timestamp_column and profile.late_arriving_window_days > 0:
            predicates = [
                f"DBT_INTERNAL_DEST.{profile.timestamp_column} >= DATEADD(day, -{profile.late_arriving_window_days}, CURRENT_DATE())"
            ]
        elif profile.partition_column:
            predicates = [
                f"DBT_INTERNAL_DEST.{profile.partition_column} >= DATEADD(day, -7, CURRENT_DATE())"
            ]
        rationale_parts.append(
            f"Late-arriving data pattern (window: {profile.late_arriving_window_days}d): "
            "delete+insert on affected partitions is more reliable than merge for out-of-order data"
        )
        on_schema_change = "append_new_columns"

    elif profile.update_pattern == ModelUpdatePattern.UPSERT:
        strategy = IncrementalStrategy.MERGE
        if profile.has_unique_key:
            unique_key = f"{profile.model_name}_id"
        if profile.has_timestamp_column and profile.timestamp_column:
            predicates = [
                f"DBT_INTERNAL_DEST.{profile.timestamp_column} >= DATEADD(day, -3, CURRENT_DATE())"
            ]
        rationale_parts.append(
            "Upsert pattern: rows may be created or updated — merge strategy with unique_key "
            "ensures idempotent load without duplicates"
        )
        on_schema_change = "sync_all_columns"

    elif profile.update_pattern == ModelUpdatePattern.SCD_TYPE_2:
        strategy = IncrementalStrategy.MERGE
        unique_key = f"{profile.model_name}_surrogate_key"
        rationale_parts.append(
            "SCD Type 2: merge strategy with surrogate key — tracks record history "
            "by inserting new versions and closing old ones. Pair with is_current flag logic in model SQL."
        )
        on_schema_change = "fail"  # SCD schemas should never change unexpectedly

    elif profile.update_pattern == ModelUpdatePattern.FULL_REPLACE:
        # Should not be incremental — recommend removing incremental materialisation
        strategy = IncrementalStrategy.MERGE
        full_refresh_recommended = True
        full_refresh_reason = "FULL_REPLACE pattern detected — this model should use table or view materialisation, not incremental."
        rationale_parts.append("Full replace pattern: incremental is not appropriate — change materialised to 'table'")
        on_schema_change = "sync_all_columns"

    else:
        strategy = IncrementalStrategy.MERGE
        rationale_parts.append("Default merge strategy selected")
        on_schema_change = "append_new_columns"

    dbt_snippet = _build_dbt_config(strategy, unique_key, on_schema_change, predicates)

    return IncrementalStrategyRecommendation(
        model_name=profile.model_name,
        strategy=strategy,
        unique_key=unique_key,
        incremental_predicates=predicates,
        on_schema_change=on_schema_change,
        rationale=" | ".join(rationale_parts),
        dbt_config_snippet=dbt_snippet,
        full_refresh_recommended=full_refresh_recommended,
        full_refresh_reason=full_refresh_reason,
    )


def select_strategies_for_models(profiles: List[ModelProfile]) -> List[IncrementalStrategyRecommendation]:
    """Evaluate incremental strategy for a list of model profiles."""
    return [select_incremental_strategy(p) for p in profiles]


def format_strategy_report(recommendations: List[IncrementalStrategyRecommendation]) -> str:
    lines = ["=== dbt Incremental Strategy Recommendations ==="]
    for rec in recommendations:
        lines.append(f"\nModel: {rec.model_name}")
        lines.append(f"  Strategy:      {rec.strategy.value}")
        lines.append(f"  Unique key:    {rec.unique_key or 'N/A'}")
        lines.append(f"  Schema change: {rec.on_schema_change}")
        if rec.incremental_predicates:
            lines.append(f"  Predicates:    {rec.incremental_predicates}")
        if rec.full_refresh_recommended:
            lines.append(f"  FULL REFRESH NOTE: {rec.full_refresh_reason}")
        lines.append(f"  Rationale:     {rec.rationale}")
        lines.append(f"  dbt config:\n{rec.dbt_config_snippet}")
    return "\n".join(lines)
