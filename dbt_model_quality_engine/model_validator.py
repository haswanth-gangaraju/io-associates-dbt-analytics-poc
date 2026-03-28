"""
model_validator.py
Validates dbt model SQL syntax, ref() patterns, source() patterns, and naming conventions.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional


@dataclass
class ValidationIssue:
    severity: str  # "error" | "warning"
    code: str
    message: str
    line: Optional[int] = None


@dataclass
class ModelValidationResult:
    model_name: str
    sql: str
    issues: List[ValidationIssue] = field(default_factory=list)

    @property
    def is_valid(self) -> bool:
        return not any(i.severity == "error" for i in self.issues)

    @property
    def error_count(self) -> int:
        return sum(1 for i in self.issues if i.severity == "error")

    @property
    def warning_count(self) -> int:
        return sum(1 for i in self.issues if i.severity == "warning")


# Patterns for dbt constructs
_REF_PATTERN = re.compile(r"\{\{\s*ref\s*\(\s*['\"](\w+)['\"]\s*\)\s*\}\}")
_SOURCE_PATTERN = re.compile(r"\{\{\s*source\s*\(\s*['\"](\w+)['\"]\s*,\s*['\"](\w+)['\"]\s*\)\s*\}\}")
_HARDCODED_TABLE_PATTERN = re.compile(
    r"\bFROM\s+([a-zA-Z_][a-zA-Z0-9_]*\.[a-zA-Z_][a-zA-Z0-9_]*\.[a-zA-Z_][a-zA-Z0-9_]*)\b",
    re.IGNORECASE,
)
_SELECT_STAR_PATTERN = re.compile(r"\bSELECT\s+\*\s+FROM\b", re.IGNORECASE)
_MISSING_ALIAS_CTE_PATTERN = re.compile(
    r"\bWITH\b.*?\bSELECT\b", re.IGNORECASE | re.DOTALL
)
_COMMENT_PATTERN = re.compile(r"--[^\n]*", re.MULTILINE)


def _strip_comments(sql: str) -> str:
    """Remove single-line SQL comments."""
    return _COMMENT_PATTERN.sub("", sql)


def _check_ref_usage(sql: str) -> List[ValidationIssue]:
    issues = []
    # Warn if raw table references exist (not wrapped in ref/source)
    clean = _strip_comments(sql)
    matches = _HARDCODED_TABLE_PATTERN.findall(clean)
    for match in matches:
        # Exclude common Snowflake system schemas
        if not any(sys in match.lower() for sys in ["information_schema", "snowflake"]):
            issues.append(ValidationIssue(
                severity="warning",
                code="W001",
                message=f"Hardcoded table reference detected: '{match}'. Use ref() or source() instead.",
            ))
    return issues


def _check_select_star(sql: str) -> List[ValidationIssue]:
    issues = []
    clean = _strip_comments(sql)
    if _SELECT_STAR_PATTERN.search(clean):
        issues.append(ValidationIssue(
            severity="warning",
            code="W002",
            message="SELECT * used — prefer explicit column selection for schema stability.",
        ))
    return issues


def _check_model_naming(model_name: str) -> List[ValidationIssue]:
    issues = []
    # dbt convention: snake_case, prefixed with stg_/int_/fct_/dim_
    if not re.match(r"^[a-z][a-z0-9_]*$", model_name):
        issues.append(ValidationIssue(
            severity="error",
            code="E001",
            message=f"Model name '{model_name}' does not follow snake_case convention.",
        ))
    valid_prefixes = ("stg_", "int_", "fct_", "dim_", "rpt_", "base_", "mart_")
    if not any(model_name.startswith(p) for p in valid_prefixes):
        issues.append(ValidationIssue(
            severity="warning",
            code="W003",
            message=f"Model '{model_name}' lacks a recognised dbt layer prefix (stg_, int_, fct_, dim_, rpt_).",
        ))
    return issues


def _check_ref_syntax(sql: str) -> List[ValidationIssue]:
    """Check ref() calls for correct quoting."""
    issues = []
    # Detect ref() without quotes — e.g. {{ ref(orders) }}
    bad_ref = re.findall(r"""\{\{\s*ref\s*\(\s*([^'")\s][^)]*)\s*\)\s*\}\}""", sql)
    for match in bad_ref:
        issues.append(ValidationIssue(
            severity="error",
            code="E002",
            message=f"ref() call missing quotes around model name: ref({match})",
        ))
    return issues


def _check_source_syntax(sql: str) -> List[ValidationIssue]:
    """Check source() calls for correct two-argument form."""
    issues = []
    # Detect source() with only one argument
    single_arg_source = re.findall(
        r"\{\{\s*source\s*\(\s*['\"][^'\"]+['\"]\s*\)\s*\}\}", sql
    )
    for _ in single_arg_source:
        issues.append(ValidationIssue(
            severity="error",
            code="E003",
            message="source() call must have two arguments: source('schema_name', 'table_name')",
        ))
    return issues


def _check_cte_structure(sql: str) -> List[ValidationIssue]:
    """Warn if model has no CTEs (inline subqueries are less readable)."""
    issues = []
    clean = _strip_comments(sql)
    has_with = bool(re.search(r"^\s*WITH\b", clean, re.IGNORECASE | re.MULTILINE))
    has_subquery = bool(re.search(r"\(\s*SELECT\b", clean, re.IGNORECASE))
    if has_subquery and not has_with:
        issues.append(ValidationIssue(
            severity="warning",
            code="W004",
            message="Inline subquery detected without CTE wrapper. Consider refactoring to CTEs for readability.",
        ))
    return issues


def validate_model(model_name: str, sql: str) -> ModelValidationResult:
    """Run all validation checks on a dbt model's SQL."""
    result = ModelValidationResult(model_name=model_name, sql=sql)
    result.issues.extend(_check_model_naming(model_name))
    result.issues.extend(_check_ref_syntax(sql))
    result.issues.extend(_check_source_syntax(sql))
    result.issues.extend(_check_ref_usage(sql))
    result.issues.extend(_check_select_star(sql))
    result.issues.extend(_check_cte_structure(sql))
    return result


def validate_model_file(path: Path) -> ModelValidationResult:
    """Validate a dbt model .sql file on disk."""
    model_name = path.stem
    sql = path.read_text(encoding="utf-8")
    return validate_model(model_name, sql)


def validate_models_in_directory(models_dir: Path) -> List[ModelValidationResult]:
    """Validate all .sql files in a dbt models directory."""
    results = []
    for sql_file in sorted(models_dir.rglob("*.sql")):
        results.append(validate_model_file(sql_file))
    return results


def format_validation_report(results: List[ModelValidationResult]) -> str:
    """Return a human-readable validation report."""
    lines = ["=== dbt Model Validation Report ==="]
    total_errors = 0
    total_warnings = 0
    for r in results:
        status = "PASS" if r.is_valid else "FAIL"
        lines.append(f"\n[{status}] {r.model_name} — {r.error_count} errors, {r.warning_count} warnings")
        for issue in r.issues:
            prefix = "  ERROR" if issue.severity == "error" else "  WARN "
            lines.append(f"    {prefix} [{issue.code}] {issue.message}")
        total_errors += r.error_count
        total_warnings += r.warning_count
    lines.append(f"\nSummary: {len(results)} models, {total_errors} errors, {total_warnings} warnings")
    return "\n".join(lines)
