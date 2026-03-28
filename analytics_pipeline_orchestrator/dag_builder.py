"""
dag_builder.py
Builds a dbt model execution DAG with dependency resolution,
parallel execution planning, and layer-aware scheduling.
"""
from __future__ import annotations

import re
from collections import defaultdict, deque
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple


@dataclass
class DbtModelNode:
    name: str
    layer: str  # "staging" | "intermediate" | "mart" | "reporting"
    depends_on: List[str] = field(default_factory=list)
    materialization: str = "view"
    tags: List[str] = field(default_factory=list)
    estimated_runtime_s: float = 10.0

    @property
    def layer_order(self) -> int:
        """Numeric ordering for layer execution sequencing."""
        order = {"staging": 0, "intermediate": 1, "mart": 2, "reporting": 3}
        return order.get(self.layer, 99)


@dataclass
class ExecutionBatch:
    batch_number: int
    models: List[str]
    estimated_runtime_s: float  # max of models in batch (parallel execution)

    @property
    def model_count(self) -> int:
        return len(self.models)


@dataclass
class DagExecutionPlan:
    batches: List[ExecutionBatch]
    total_models: int
    parallelism_factor: float  # serial_time / parallel_time
    critical_path: List[str]
    estimated_total_runtime_s: float

    @property
    def batch_count(self) -> int:
        return len(self.batches)


class DbtDagBuilder:
    """
    Builds and resolves a dbt model execution DAG.
    Supports topological ordering, parallel batch planning, and critical path analysis.
    """

    def __init__(self) -> None:
        self._nodes: Dict[str, DbtModelNode] = {}
        self._adj: Dict[str, List[str]] = defaultdict(list)   # upstream -> downstream
        self._radj: Dict[str, List[str]] = defaultdict(list)  # downstream -> upstream

    def add_model(self, model: DbtModelNode) -> None:
        self._nodes[model.name] = model
        for dep in model.depends_on:
            self._adj[dep].append(model.name)
            self._radj[model.name].append(dep)

    def add_models(self, models: List[DbtModelNode]) -> None:
        for m in models:
            self.add_model(m)

    def get_topological_order(self) -> List[str]:
        """Kahn's algorithm — return models in execution order."""
        in_degree: Dict[str, int] = {name: 0 for name in self._nodes}
        for name in self._nodes:
            for dep in self._radj.get(name, []):
                if dep in in_degree:
                    in_degree[name] += 1

        queue = deque(name for name, deg in in_degree.items() if deg == 0)
        order: List[str] = []

        while queue:
            name = queue.popleft()
            order.append(name)
            for child in self._adj.get(name, []):
                if child in in_degree:
                    in_degree[child] -= 1
                    if in_degree[child] == 0:
                        queue.append(child)

        return order

    def has_cycles(self) -> bool:
        order = self.get_topological_order()
        return len(order) != len(self._nodes)

    def get_critical_path(self) -> List[str]:
        """
        Find the longest path through the DAG (critical path for parallel execution).
        Uses dynamic programming on the topological order.
        """
        order = self.get_topological_order()
        if not order:
            return []

        # dp[node] = (cumulative_runtime, predecessor)
        dp: Dict[str, Tuple[float, Optional[str]]] = {}
        for name in order:
            node = self._nodes.get(name)
            own_time = node.estimated_runtime_s if node else 10.0
            deps = self._radj.get(name, [])
            if not deps:
                dp[name] = (own_time, None)
            else:
                best_dep = max(
                    (d for d in deps if d in dp),
                    key=lambda d: dp[d][0],
                    default=None,
                )
                parent_time = dp[best_dep][0] if best_dep else 0.0
                dp[name] = (parent_time + own_time, best_dep)

        # Find the end node with maximum cumulative runtime
        if not dp:
            return []
        end_node = max(dp, key=lambda n: dp[n][0])

        # Trace back
        path: List[str] = []
        current: Optional[str] = end_node
        while current:
            path.append(current)
            current = dp[current][1]
        path.reverse()
        return path

    def build_parallel_batches(self, max_parallel: int = 8) -> List[ExecutionBatch]:
        """
        Produce execution batches where all models in a batch can run in parallel.
        Models in the same batch have no dependencies between them.
        """
        order = self.get_topological_order()
        completed: Set[str] = set()
        batches: List[ExecutionBatch] = []
        remaining = set(order)
        batch_num = 1

        while remaining:
            # Find all models whose dependencies are all completed
            ready = [
                name for name in remaining
                if all(dep in completed or dep not in self._nodes
                       for dep in self._radj.get(name, []))
            ]
            if not ready:
                break  # Cycle protection

            # Limit parallelism
            batch_models = ready[:max_parallel]
            batch_runtime = max(
                (self._nodes[m].estimated_runtime_s for m in batch_models if m in self._nodes),
                default=10.0,
            )
            batches.append(ExecutionBatch(
                batch_number=batch_num,
                models=batch_models,
                estimated_runtime_s=batch_runtime,
            ))
            for m in batch_models:
                completed.add(m)
                remaining.discard(m)
            batch_num += 1

        return batches

    def build_execution_plan(self, max_parallel: int = 8) -> DagExecutionPlan:
        """Build a full execution plan with batches and timing estimates."""
        batches = self.build_parallel_batches(max_parallel=max_parallel)
        total_models = len(self._nodes)

        # Serial runtime (sum of all model times)
        serial_time = sum(
            n.estimated_runtime_s for n in self._nodes.values()
        )

        # Parallel runtime (sum of batch max times)
        parallel_time = sum(b.estimated_runtime_s for b in batches)

        parallelism_factor = serial_time / parallel_time if parallel_time > 0 else 1.0

        critical_path = self.get_critical_path()

        return DagExecutionPlan(
            batches=batches,
            total_models=total_models,
            parallelism_factor=parallelism_factor,
            critical_path=critical_path,
            estimated_total_runtime_s=parallel_time,
        )

    def get_selectors(self, selector: str) -> List[str]:
        """
        Support basic dbt selector syntax:
        - "model_name"         → just that model
        - "+model_name"        → model + all ancestors
        - "model_name+"        → model + all descendants
        - "+model_name+"       → model + ancestors + descendants
        - "tag:some_tag"       → all models with that tag
        """
        if selector.startswith("tag:"):
            tag = selector[4:]
            return [
                name for name, node in self._nodes.items()
                if tag in node.tags
            ]

        plus_before = selector.startswith("+")
        plus_after = selector.endswith("+")
        model_name = selector.strip("+")

        if model_name not in self._nodes:
            return []

        result = {model_name}

        if plus_before:
            # Include all ancestors
            visited: Set[str] = set()
            queue = deque([model_name])
            while queue:
                current = queue.popleft()
                for parent in self._radj.get(current, []):
                    if parent not in visited and parent in self._nodes:
                        visited.add(parent)
                        result.add(parent)
                        queue.append(parent)

        if plus_after:
            # Include all descendants
            visited2: Set[str] = set()
            queue2 = deque([model_name])
            while queue2:
                current = queue2.popleft()
                for child in self._adj.get(current, []):
                    if child not in visited2 and child in self._nodes:
                        visited2.add(child)
                        result.add(child)
                        queue2.append(child)

        return list(result)


def format_execution_plan(plan: DagExecutionPlan) -> str:
    lines = [
        "=== dbt DAG Execution Plan ===",
        f"Total models:      {plan.total_models}",
        f"Execution batches: {plan.batch_count}",
        f"Est. total time:   {plan.estimated_total_runtime_s:.1f}s",
        f"Parallelism gain:  {plan.parallelism_factor:.1f}x",
        f"Critical path ({len(plan.critical_path)} models): {' → '.join(plan.critical_path)}",
        "",
        "Batches:",
    ]
    for batch in plan.batches:
        lines.append(
            f"  Batch {batch.batch_number} ({batch.model_count} models, "
            f"~{batch.estimated_runtime_s:.0f}s): {', '.join(batch.models)}"
        )
    return "\n".join(lines)
