"""Tests for analytics_pipeline_orchestrator.dag_builder"""
import pytest
from analytics_pipeline_orchestrator.dag_builder import (
    DbtModelNode,
    DbtDagBuilder,
    format_execution_plan,
)


def make_node(name, depends_on=None, layer="staging", runtime=10.0, tags=None, materialization="view"):
    return DbtModelNode(
        name=name,
        layer=layer,
        depends_on=depends_on or [],
        estimated_runtime_s=runtime,
        tags=tags or [],
        materialization=materialization,
    )


def build_linear_dag():
    builder = DbtDagBuilder()
    builder.add_models([
        make_node("stg_orders", layer="staging"),
        make_node("int_orders", depends_on=["stg_orders"], layer="intermediate"),
        make_node("fct_orders", depends_on=["int_orders"], layer="mart"),
    ])
    return builder


def test_single_model_topological_order():
    builder = DbtDagBuilder()
    builder.add_model(make_node("stg_orders"))
    order = builder.get_topological_order()
    assert order == ["stg_orders"]


def test_linear_topological_order():
    builder = build_linear_dag()
    order = builder.get_topological_order()
    assert order.index("stg_orders") < order.index("int_orders") < order.index("fct_orders")


def test_no_cycles_in_valid_dag():
    builder = build_linear_dag()
    assert builder.has_cycles() is False


def test_parallel_models_in_same_batch():
    builder = DbtDagBuilder()
    builder.add_models([
        make_node("stg_a"),
        make_node("stg_b"),
        make_node("fct_combined", depends_on=["stg_a", "stg_b"], layer="mart"),
    ])
    batches = builder.build_parallel_batches()
    # stg_a and stg_b should be in the same first batch
    assert len(batches) >= 2
    first_batch_models = set(batches[0].models)
    assert "stg_a" in first_batch_models
    assert "stg_b" in first_batch_models


def test_dependent_models_in_different_batches():
    builder = build_linear_dag()
    batches = builder.build_parallel_batches()
    batch_map = {m: b.batch_number for b in batches for m in b.models}
    assert batch_map["stg_orders"] < batch_map["int_orders"] < batch_map["fct_orders"]


def test_critical_path_traverses_longest_chain():
    builder = DbtDagBuilder()
    builder.add_models([
        make_node("stg_a", runtime=5.0),
        make_node("int_b", depends_on=["stg_a"], runtime=15.0),
        make_node("fct_c", depends_on=["int_b"], runtime=10.0),
        make_node("stg_short", runtime=2.0),  # Short isolated chain
    ])
    critical = builder.get_critical_path()
    assert "fct_c" in critical
    assert len(critical) >= 2


def test_execution_plan_total_models():
    builder = build_linear_dag()
    plan = builder.build_execution_plan()
    assert plan.total_models == 3


def test_execution_plan_parallelism_factor_greater_than_one():
    builder = DbtDagBuilder()
    builder.add_models([
        make_node("stg_a", runtime=10.0),
        make_node("stg_b", runtime=10.0),
        make_node("fct_c", depends_on=["stg_a", "stg_b"], runtime=10.0),
    ])
    plan = builder.build_execution_plan()
    # Serial = 30s, parallel = 20s -> factor ~1.5
    assert plan.parallelism_factor > 1.0


def test_selector_single_model():
    builder = build_linear_dag()
    result = builder.get_selectors("int_orders")
    assert result == ["int_orders"]


def test_selector_plus_before_includes_ancestors():
    builder = build_linear_dag()
    result = builder.get_selectors("+fct_orders")
    assert "stg_orders" in result
    assert "int_orders" in result
    assert "fct_orders" in result


def test_selector_plus_after_includes_descendants():
    builder = build_linear_dag()
    result = builder.get_selectors("stg_orders+")
    assert "int_orders" in result
    assert "fct_orders" in result
    assert "stg_orders" in result


def test_selector_tag_based():
    builder = DbtDagBuilder()
    builder.add_models([
        make_node("stg_a", tags=["finance"]),
        make_node("stg_b", tags=["marketing"]),
        make_node("fct_c", depends_on=["stg_a"], tags=["finance"]),
    ])
    finance_models = builder.get_selectors("tag:finance")
    assert "stg_a" in finance_models
    assert "fct_c" in finance_models
    assert "stg_b" not in finance_models


def test_selector_unknown_model_returns_empty():
    builder = build_linear_dag()
    result = builder.get_selectors("non_existent_model")
    assert result == []


def test_max_parallel_respected():
    builder = DbtDagBuilder()
    builder.add_models([make_node(f"stg_{i}") for i in range(10)])
    batches = builder.build_parallel_batches(max_parallel=4)
    for batch in batches:
        assert batch.model_count <= 4


def test_format_execution_plan_output():
    builder = build_linear_dag()
    plan = builder.build_execution_plan()
    output = format_execution_plan(plan)
    assert "Execution Plan" in output
    assert "Batch" in output
