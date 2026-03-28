"""
lineage_builder.py
Builds a model dependency graph from a dbt manifest.json and provides
lineage traversal, upstream/downstream analysis, and DAG validation.
"""
from __future__ import annotations

import json
from collections import defaultdict, deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Set


@dataclass
class DbtNode:
    unique_id: str
    name: str
    resource_type: str  # "model" | "source" | "seed" | "test"
    depends_on: List[str] = field(default_factory=list)
    tags: List[str] = field(default_factory=list)
    materialized: str = "view"
    schema: str = ""
    database: str = ""

    @property
    def is_model(self) -> bool:
        return self.resource_type == "model"

    @property
    def is_source(self) -> bool:
        return self.resource_type == "source"


@dataclass
class LineageGraph:
    nodes: Dict[str, DbtNode] = field(default_factory=dict)
    _adj: Dict[str, List[str]] = field(default_factory=lambda: defaultdict(list))
    _radj: Dict[str, List[str]] = field(default_factory=lambda: defaultdict(list))

    def add_node(self, node: DbtNode) -> None:
        self.nodes[node.unique_id] = node
        for dep in node.depends_on:
            self._adj[dep].append(node.unique_id)
            self._radj[node.unique_id].append(dep)

    def get_upstream(self, node_id: str, depth: int = -1) -> Set[str]:
        """Return all upstream (ancestor) node IDs."""
        visited: Set[str] = set()
        queue = deque([(node_id, 0)])
        while queue:
            current, d = queue.popleft()
            if current in visited:
                continue
            visited.add(current)
            if depth >= 0 and d >= depth:
                continue
            for parent in self._radj.get(current, []):
                queue.append((parent, d + 1))
        visited.discard(node_id)
        return visited

    def get_downstream(self, node_id: str, depth: int = -1) -> Set[str]:
        """Return all downstream (descendant) node IDs."""
        visited: Set[str] = set()
        queue = deque([(node_id, 0)])
        while queue:
            current, d = queue.popleft()
            if current in visited:
                continue
            visited.add(current)
            if depth >= 0 and d >= depth:
                continue
            for child in self._adj.get(current, []):
                queue.append((child, d + 1))
        visited.discard(node_id)
        return visited

    def get_layer_order(self) -> List[str]:
        """Return model unique_ids in topological execution order (Kahn's algorithm)."""
        in_degree: Dict[str, int] = {uid: 0 for uid in self.nodes}
        for uid in self.nodes:
            for dep in self._radj.get(uid, []):
                if dep in in_degree:
                    in_degree[uid] += 1

        queue = deque(uid for uid, deg in in_degree.items() if deg == 0)
        order: List[str] = []
        while queue:
            uid = queue.popleft()
            order.append(uid)
            for child in self._adj.get(uid, []):
                if child in in_degree:
                    in_degree[child] -= 1
                    if in_degree[child] == 0:
                        queue.append(child)
        return order

    def detect_cycles(self) -> List[List[str]]:
        """Detect circular dependencies. Returns list of cycles found."""
        order = self.get_layer_order()
        if len(order) == len(self.nodes):
            return []
        # Nodes not in topological order are part of a cycle
        ordered_set = set(order)
        cycle_nodes = [uid for uid in self.nodes if uid not in ordered_set]
        return [cycle_nodes]  # Simplified: return as single group

    def get_direct_parents(self, node_id: str) -> List[str]:
        return list(self._radj.get(node_id, []))

    def get_direct_children(self, node_id: str) -> List[str]:
        return list(self._adj.get(node_id, []))

    def get_model_nodes(self) -> List[DbtNode]:
        return [n for n in self.nodes.values() if n.is_model]

    def get_source_nodes(self) -> List[DbtNode]:
        return [n for n in self.nodes.values() if n.is_source]

    def get_root_models(self) -> List[DbtNode]:
        """Models with no model parents (depend only on sources or nothing)."""
        roots = []
        for node in self.get_model_nodes():
            parents = self._radj.get(node.unique_id, [])
            model_parents = [p for p in parents if p in self.nodes and self.nodes[p].is_model]
            if not model_parents:
                roots.append(node)
        return roots

    def get_leaf_models(self) -> List[DbtNode]:
        """Models with no children (final outputs / mart layer)."""
        return [
            node for node in self.get_model_nodes()
            if not self._adj.get(node.unique_id)
        ]


def build_lineage_from_manifest(manifest_data: dict) -> LineageGraph:
    """Build a LineageGraph from a parsed dbt manifest.json dict."""
    graph = LineageGraph()

    # Process nodes (models, seeds, tests)
    for uid, node_data in manifest_data.get("nodes", {}).items():
        resource_type = node_data.get("resource_type", "")
        if resource_type not in ("model", "seed", "test"):
            continue
        depends_on_nodes = node_data.get("depends_on", {}).get("nodes", [])
        config = node_data.get("config", {})
        node = DbtNode(
            unique_id=uid,
            name=node_data.get("name", ""),
            resource_type=resource_type,
            depends_on=depends_on_nodes,
            tags=node_data.get("tags", []),
            materialized=config.get("materialized", "view"),
            schema=node_data.get("schema", ""),
            database=node_data.get("database", ""),
        )
        graph.add_node(node)

    # Process sources
    for uid, source_data in manifest_data.get("sources", {}).items():
        node = DbtNode(
            unique_id=uid,
            name=source_data.get("name", ""),
            resource_type="source",
            depends_on=[],
            schema=source_data.get("schema", ""),
            database=source_data.get("database", ""),
        )
        graph.add_node(node)

    return graph


def build_lineage_from_manifest_file(manifest_path: Path) -> LineageGraph:
    """Load and parse a dbt manifest.json file into a LineageGraph."""
    with open(manifest_path, encoding="utf-8") as f:
        manifest_data = json.load(f)
    return build_lineage_from_manifest(manifest_data)


def build_lineage_from_manifest_dict(manifest_data: dict) -> LineageGraph:
    """Convenience wrapper — identical to build_lineage_from_manifest."""
    return build_lineage_from_manifest(manifest_data)


def format_lineage_summary(graph: LineageGraph) -> str:
    """Return a human-readable lineage summary."""
    model_nodes = graph.get_model_nodes()
    source_nodes = graph.get_source_nodes()
    roots = graph.get_root_models()
    leaves = graph.get_leaf_models()
    cycles = graph.detect_cycles()
    order = graph.get_layer_order()

    lines = [
        "=== dbt Lineage Graph Summary ===",
        f"Total nodes:  {len(graph.nodes)}",
        f"Models:       {len(model_nodes)}",
        f"Sources:      {len(source_nodes)}",
        f"Root models:  {len(roots)} ({', '.join(n.name for n in roots[:5])}{'...' if len(roots) > 5 else ''})",
        f"Leaf models:  {len(leaves)} ({', '.join(n.name for n in leaves[:5])}{'...' if len(leaves) > 5 else ''})",
        f"Topo order:   {len(order)} nodes resolved",
        f"Cycles:       {'NONE' if not cycles else str(cycles)}",
    ]
    return "\n".join(lines)
