"""Tests for analytics_pipeline_orchestrator.incremental_strategy_selector"""
import pytest
from analytics_pipeline_orchestrator.incremental_strategy_selector import (
    ModelProfile,
    ModelUpdatePattern,
    IncrementalStrategy,
    select_incremental_strategy,
    select_strategies_for_models,
    format_strategy_report,
)


def make_profile(
    name="fct_orders",
    layer="mart",
    rows=1_000_000,
    daily_rows=50_000,
    has_unique_key=True,
    pattern=ModelUpdatePattern.UPSERT,
    has_timestamp=True,
    timestamp_col="updated_at",
    partition_col=None,
    late_window=0,
) -> ModelProfile:
    return ModelProfile(
        model_name=name,
        layer=layer,
        row_count_estimate=rows,
        daily_new_rows_estimate=daily_rows,
        has_unique_key=has_unique_key,
        update_pattern=pattern,
        has_timestamp_column=has_timestamp,
        timestamp_column=timestamp_col,
        partition_column=partition_col,
        late_arriving_window_days=late_window,
    )


def test_append_only_gets_append_strategy():
    profile = make_profile(pattern=ModelUpdatePattern.APPEND_ONLY)
    rec = select_incremental_strategy(profile)
    assert rec.strategy == IncrementalStrategy.APPEND


def test_upsert_gets_merge_strategy():
    profile = make_profile(pattern=ModelUpdatePattern.UPSERT)
    rec = select_incremental_strategy(profile)
    assert rec.strategy == IncrementalStrategy.MERGE


def test_late_arriving_gets_delete_insert():
    profile = make_profile(
        pattern=ModelUpdatePattern.LATE_ARRIVING_DATA,
        late_window=7,
    )
    rec = select_incremental_strategy(profile)
    assert rec.strategy == IncrementalStrategy.DELETE_INSERT


def test_scd_type2_gets_merge():
    profile = make_profile(pattern=ModelUpdatePattern.SCD_TYPE_2)
    rec = select_incremental_strategy(profile)
    assert rec.strategy == IncrementalStrategy.MERGE


def test_full_replace_recommends_full_refresh():
    profile = make_profile(pattern=ModelUpdatePattern.FULL_REPLACE)
    rec = select_incremental_strategy(profile)
    assert rec.full_refresh_recommended is True


def test_small_table_full_refresh_recommended():
    profile = make_profile(rows=50_000, daily_rows=5_000)
    rec = select_incremental_strategy(profile)
    assert rec.full_refresh_recommended is True


def test_unique_key_set_for_merge():
    profile = make_profile(name="fct_sales", pattern=ModelUpdatePattern.UPSERT)
    rec = select_incremental_strategy(profile)
    assert rec.unique_key is not None
    assert "fct_sales" in rec.unique_key


def test_append_strategy_no_unique_key():
    profile = make_profile(pattern=ModelUpdatePattern.APPEND_ONLY)
    rec = select_incremental_strategy(profile)
    assert rec.unique_key is None


def test_on_schema_change_conservative_for_scd():
    profile = make_profile(pattern=ModelUpdatePattern.SCD_TYPE_2)
    rec = select_incremental_strategy(profile)
    assert rec.on_schema_change == "fail"


def test_incremental_predicates_set_for_upsert_with_timestamp():
    profile = make_profile(pattern=ModelUpdatePattern.UPSERT, has_timestamp=True, timestamp_col="updated_at")
    rec = select_incremental_strategy(profile)
    assert len(rec.incremental_predicates) > 0


def test_incremental_predicates_set_for_late_arriving():
    profile = make_profile(
        pattern=ModelUpdatePattern.LATE_ARRIVING_DATA,
        late_window=7,
        has_timestamp=True,
        timestamp_col="event_date",
    )
    rec = select_incremental_strategy(profile)
    assert len(rec.incremental_predicates) > 0


def test_dbt_config_snippet_contains_strategy():
    profile = make_profile(pattern=ModelUpdatePattern.UPSERT)
    rec = select_incremental_strategy(profile)
    assert "merge" in rec.dbt_config_snippet


def test_dbt_config_snippet_contains_incremental():
    profile = make_profile()
    rec = select_incremental_strategy(profile)
    assert "incremental" in rec.dbt_config_snippet


def test_select_strategies_for_list():
    profiles = [
        make_profile("fct_orders", pattern=ModelUpdatePattern.UPSERT),
        make_profile("stg_events", pattern=ModelUpdatePattern.APPEND_ONLY, rows=50000),
    ]
    recs = select_strategies_for_models(profiles)
    assert len(recs) == 2
    assert recs[0].strategy == IncrementalStrategy.MERGE
    assert recs[1].strategy == IncrementalStrategy.APPEND


def test_format_strategy_report():
    profile = make_profile()
    rec = select_incremental_strategy(profile)
    report = format_strategy_report([rec])
    assert "fct_orders" in report
    assert "Strategy" in report
