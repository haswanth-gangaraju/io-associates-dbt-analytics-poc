"""Tests for dbt_model_quality_engine.lineage_builder"""
import pytest
from dbt_model_quality_engine.lineage_builder import (
    DbtNode,
    LineageGraph,
    build_lineage_from_manifest,
    format_lineage_summary,
)

# ── Helper ────────────────────────────────────────────────────────────────────

def make_manifest(models: list, sources: list = None) -> dict:
    nodes = {}
    for m in models:
        uid = f"model.project.{m['name']}"
        nodes[uid] = {
            "name": m["name"],
            "resource_type": "model",
            "depends_on": {"nodes": [f"model.project.{d}" for d in m.get("depends_on", [])]},
            "config": {"materialized": m.get("materialized", "view")},
            "tags": m.get("tags", []),
            "schema": m.get("schema", "analytics"),
            "database": "db",
        }
    srcs = {}
    for s in (sources or []):
        uid = f"source.project.{s['source']}.{s['name']}"
        srcs[uid] = {"name": s["name"], "source_name": s["source"], "schema": "raw", "database": "db"}
    return {"nodes": nodes, "sources": srcs}


# ── Basic graph construction ───────────────────────────────────────────────────

def test_single_node_graph():
    manifest = make_manifest([{"name": "stg_orders"}])
    graph = build_lineage_from_manifest(manifest)
    assert len(graph.get_model_nodes()) == 1


def test_two_node_linear_dependency():
    manifest = make_manifest([
        {"name": "stg_orders"},
        {"name": "fct_orders", "depends_on": ["stg_orders"]},
    ])
    graph = build_lineage_from_manifest(manifest)
    assert len(graph.get_model_nodes()) == 2


def test_source_nodes_loaded():
    manifest = make_manifest(
        [{"name": "stg_orders"}],
        sources=[{"source": "raw", "name": "orders"}],
    )
    graph = build_lineage_from_manifest(manifest)
    assert len(graph.get_source_nodes()) == 1


def test_topological_order_respects_dependencies():
    manifest = make_manifest([
        {"name": "stg_orders"},
        {"name": "int_orders", "depends_on": ["stg_orders"]},
        {"name": "fct_orders", "depends_on": ["int_orders"]},
    ])
    graph = build_lineage_from_manifest(manifest)
    order = graph.get_layer_order()
    names = [graph.nodes[uid].name for uid in order if uid in graph.nodes]
    stg_idx = names.index("stg_orders")
    int_idx = names.index("int_orders")
    fct_idx = names.index("fct_orders")
    assert stg_idx < int_idx < fct_idx


def test_no_cycles_detected_in_valid_dag():
    manifest = make_manifest([
        {"name": "stg_a"},
        {"name": "int_b", "depends_on": ["stg_a"]},
        {"name": "fct_c", "depends_on": ["int_b"]},
    ])
    graph = build_lineage_from_manifest(manifest)
    assert graph.detect_cycles() == []


def test_root_models_have_no_model_parents():
    manifest = make_manifest([
        {"name": "stg_orders"},
        {"name": "stg_customers"},
        {"name": "fct_orders", "depends_on": ["stg_orders", "stg_customers"]},
    ])
    graph = build_lineage_from_manifest(manifest)
    roots = graph.get_root_models()
    root_names = {n.name for n in roots}
    assert "stg_orders" in root_names
    assert "stg_customers" in root_names
    assert "fct_orders" not in root_names


def test_leaf_models_have_no_children():
    manifest = make_manifest([
        {"name": "stg_orders"},
        {"name": "fct_orders", "depends_on": ["stg_orders"]},
    ])
    graph = build_lineage_from_manifest(manifest)
    leaves = graph.get_leaf_models()
    leaf_names = {n.name for n in leaves}
    assert "fct_orders" in leaf_names
    assert "stg_orders" not in leaf_names


def test_get_upstream_returns_ancestors():
    manifest = make_manifest([
        {"name": "stg_orders"},
        {"name": "int_orders", "depends_on": ["stg_orders"]},
        {"name": "fct_orders", "depends_on": ["int_orders"]},
    ])
    graph = build_lineage_from_manifest(manifest)
    fct_uid = "model.project.fct_orders"
    upstream = graph.get_upstream(fct_uid)
    upstream_names = {graph.nodes[uid].name for uid in upstream if uid in graph.nodes}
    assert "stg_orders" in upstream_names
    assert "int_orders" in upstream_names


def test_get_downstream_returns_descendants():
    manifest = make_manifest([
        {"name": "stg_orders"},
        {"name": "int_orders", "depends_on": ["stg_orders"]},
        {"name": "fct_orders", "depends_on": ["int_orders"]},
    ])
    graph = build_lineage_from_manifest(manifest)
    stg_uid = "model.project.stg_orders"
    downstream = graph.get_downstream(stg_uid)
    downstream_names = {graph.nodes[uid].name for uid in downstream if uid in graph.nodes}
    assert "int_orders" in downstream_names
    assert "fct_orders" in downstream_names


def test_direct_parents():
    manifest = make_manifest([
        {"name": "stg_a"},
        {"name": "stg_b"},
        {"name": "int_combined", "depends_on": ["stg_a", "stg_b"]},
    ])
    graph = build_lineage_from_manifest(manifest)
    int_uid = "model.project.int_combined"
    parents = graph.get_direct_parents(int_uid)
    parent_names = {graph.nodes[p].name for p in parents if p in graph.nodes}
    assert "stg_a" in parent_names
    assert "stg_b" in parent_names


def test_empty_manifest():
    graph = build_lineage_from_manifest({"nodes": {}, "sources": {}})
    assert len(graph.nodes) == 0
    assert graph.get_model_nodes() == []


def test_format_lineage_summary_contains_counts():
    manifest = make_manifest([
        {"name": "stg_orders"},
        {"name": "fct_orders", "depends_on": ["stg_orders"]},
    ])
    graph = build_lineage_from_manifest(manifest)
    summary = format_lineage_summary(graph)
    assert "Models" in summary
    assert "2" in summary
