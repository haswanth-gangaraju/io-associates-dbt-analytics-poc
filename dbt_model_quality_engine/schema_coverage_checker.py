"""
schema_coverage_checker.py
Checks that all dbt models have corresponding schema.yml entries with at least one test defined.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Set


@dataclass
class ModelSchemaCoverage:
    model_name: str
    has_schema_entry: bool
    has_description: bool
    column_count: int
    columns_with_tests: int
    columns_with_descriptions: int
    tests: List[str] = field(default_factory=list)

    @property
    def is_fully_covered(self) -> bool:
        return (
            self.has_schema_entry
            and self.has_description
            and self.column_count > 0
            and len(self.tests) > 0
        )

    @property
    def test_coverage_pct(self) -> float:
        if self.column_count == 0:
            return 0.0
        return round(self.columns_with_tests / self.column_count * 100, 1)


@dataclass
class SchemaCoverageReport:
    total_models: int
    covered_models: int
    uncovered_models: List[str]
    model_coverage: List[ModelSchemaCoverage]

    @property
    def coverage_pct(self) -> float:
        if self.total_models == 0:
            return 0.0
        return round(self.covered_models / self.total_models * 100, 1)

    @property
    def passes_threshold(self) -> bool:
        return self.coverage_pct >= 80.0


def _parse_schema_yaml_models(schema_content: str) -> Dict[str, Dict]:
    """
    Parse a schema.yml string and extract model definitions.
    Returns a dict of model_name -> {description, columns, tests}.
    Uses regex-based parsing for portability without yaml dependency.
    """
    models: Dict[str, Dict] = {}

    # Split into model blocks by finding 'name:' entries under 'models:'
    # Simple line-by-line state machine
    current_model: Optional[str] = None
    current_col: Optional[str] = None
    in_models_section = False
    indent_stack: List[int] = []

    lines = schema_content.splitlines()

    for line in lines:
        stripped = line.lstrip()
        indent = len(line) - len(stripped)

        if stripped.startswith("models:"):
            in_models_section = True
            continue

        if not in_models_section:
            continue

        if stripped.startswith("- name:"):
            # Could be a model name or column name
            name_val = stripped[len("- name:"):].strip()
            if indent <= 2:
                # Top-level model
                current_model = name_val
                current_col = None
                models[current_model] = {
                    "description": "",
                    "columns": {},
                    "tests": [],
                }
            elif current_model and indent > 4:
                # Column entry
                current_col = name_val
                models[current_model]["columns"][current_col] = {"tests": [], "description": ""}

        elif stripped.startswith("description:") and current_model:
            desc = stripped[len("description:"):].strip().strip("'\"")
            if current_col and current_col in models[current_model]["columns"]:
                models[current_model]["columns"][current_col]["description"] = desc
            else:
                models[current_model]["description"] = desc

        elif stripped.startswith("- ") and current_col and current_model:
            # Test entry under a column
            test_name = stripped[2:].strip()
            if test_name and current_col in models[current_model]["columns"]:
                models[current_model]["columns"][current_col]["tests"].append(test_name)

        elif stripped.startswith("tests:") and current_col is None and current_model:
            pass  # Model-level tests section

    return models


def check_schema_coverage(
    sql_models: List[str],
    schema_content: str,
) -> SchemaCoverageReport:
    """
    Check schema coverage for a list of model names against a schema.yml string.

    Args:
        sql_models: List of model names derived from .sql files
        schema_content: Full text content of the schema.yml file

    Returns:
        SchemaCoverageReport with per-model coverage details
    """
    schema_models = _parse_schema_yaml_models(schema_content)

    model_coverages = []
    uncovered = []

    for model_name in sql_models:
        if model_name not in schema_models:
            coverage = ModelSchemaCoverage(
                model_name=model_name,
                has_schema_entry=False,
                has_description=False,
                column_count=0,
                columns_with_tests=0,
                columns_with_descriptions=0,
                tests=[],
            )
            uncovered.append(model_name)
        else:
            entry = schema_models[model_name]
            columns = entry.get("columns", {})
            col_count = len(columns)
            cols_with_tests = sum(1 for c in columns.values() if c.get("tests"))
            cols_with_desc = sum(1 for c in columns.values() if c.get("description"))
            all_tests = []
            for c in columns.values():
                all_tests.extend(c.get("tests", []))

            coverage = ModelSchemaCoverage(
                model_name=model_name,
                has_schema_entry=True,
                has_description=bool(entry.get("description")),
                column_count=col_count,
                columns_with_tests=cols_with_tests,
                columns_with_descriptions=cols_with_desc,
                tests=all_tests,
            )

        model_coverages.append(coverage)

    covered_count = sum(1 for m in model_coverages if m.is_fully_covered)

    return SchemaCoverageReport(
        total_models=len(sql_models),
        covered_models=covered_count,
        uncovered_models=uncovered,
        model_coverage=model_coverages,
    )


def check_project_schema_coverage(project_models_dir: Path) -> SchemaCoverageReport:
    """
    Check schema coverage for all models in a dbt project models directory.
    Discovers .sql files and schema.yml, then evaluates coverage.
    """
    sql_files = list(project_models_dir.rglob("*.sql"))
    model_names = [f.stem for f in sql_files]

    schema_files = list(project_models_dir.rglob("schema.yml"))
    if not schema_files:
        # No schema.yml found — all models are uncovered
        return SchemaCoverageReport(
            total_models=len(model_names),
            covered_models=0,
            uncovered_models=model_names,
            model_coverage=[
                ModelSchemaCoverage(
                    model_name=name,
                    has_schema_entry=False,
                    has_description=False,
                    column_count=0,
                    columns_with_tests=0,
                    columns_with_descriptions=0,
                )
                for name in model_names
            ],
        )

    # Merge all schema.yml contents
    combined_schema = "\n".join(f.read_text(encoding="utf-8") for f in schema_files)
    return check_schema_coverage(model_names, combined_schema)


def format_coverage_report(report: SchemaCoverageReport) -> str:
    lines = [
        "=== dbt Schema Coverage Report ===",
        f"Coverage: {report.coverage_pct}% ({report.covered_models}/{report.total_models} models fully covered)",
        f"Threshold: {'PASS (>=80%)' if report.passes_threshold else 'FAIL (<80%)'}",
    ]
    if report.uncovered_models:
        lines.append(f"\nUncovered models ({len(report.uncovered_models)}):")
        for m in report.uncovered_models:
            lines.append(f"  - {m}")
    lines.append("\nPer-model details:")
    for m in report.model_coverage:
        status = "FULL" if m.is_fully_covered else ("PARTIAL" if m.has_schema_entry else "MISSING")
        lines.append(
            f"  [{status}] {m.model_name} — "
            f"tests: {len(m.tests)}, col coverage: {m.test_coverage_pct}%, "
            f"description: {'yes' if m.has_description else 'no'}"
        )
    return "\n".join(lines)
