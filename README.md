# io-associates-dbt-analytics-poc

**dbt Analytics Engineering POC — Model Quality Engine, Snowflake Optimisation Advisor, Transformation Validator**

Built by [Haswanth Varma Gangaraju](https://github.com/haswanth-gangaraju) as a proof-of-concept for the IO Associates **dbt Analytics Engineering Specialist (Snowflake)** contract role.

---

## What this demonstrates

This project demonstrates the depth of analytics engineering expertise required for the role:

| Capability | Module |
|---|---|
| dbt Core model quality (syntax, ref/source patterns, schema coverage) | `dbt_model_quality_engine/` |
| Snowflake query profiling, cluster key analysis, warehouse sizing | `snowflake_optimisation_advisor/` |
| dbt DAG orchestration, incremental strategy selection, source freshness | `analytics_pipeline_orchestrator/` |
| Data transformation validation (row counts, null rates, grain integrity) | `data_transformation_validator/` |

All code is genuinely functional — real logic, not stubs. 90+ test functions validate every component.

---

## Architecture

```
io-associates-dbt-analytics-poc/
├── dbt_model_quality_engine/
│   ├── model_validator.py           # SQL syntax, ref/source pattern validation
│   ├── schema_coverage_checker.py   # schema.yml coverage analysis
│   └── lineage_builder.py           # manifest.json → dependency DAG
│
├── snowflake_optimisation_advisor/
│   ├── cluster_key_analyser.py      # Query filter analysis → cluster key recommendations
│   ├── query_profiler.py            # query_history parsing, anti-pattern detection
│   └── warehouse_sizing_advisor.py  # Workload profiling → warehouse size recommendations
│
├── analytics_pipeline_orchestrator/
│   ├── dag_builder.py               # Parallel execution plan + critical path analysis
│   ├── incremental_strategy_selector.py  # Optimal dbt incremental strategy per model type
│   └── freshness_monitor.py         # Source freshness evaluation + alerting
│
├── data_transformation_validator/
│   ├── row_count_reconciler.py      # Pre/post transformation row count checks
│   ├── null_rate_tracker.py         # Null rate regression detection
│   └── grain_validator.py           # Duplicate key / fan-out detection
│
└── tests/                           # 90+ test functions across all modules
```

---

## Module Details

### dbt Model Quality Engine

**`model_validator.py`**
Validates individual dbt model `.sql` files for:
- Model naming convention (snake_case, layer prefix: `stg_`, `int_`, `fct_`, `dim_`)
- `ref()` and `source()` call syntax (quoted arguments, correct argument count)
- Hardcoded table references that should use `ref()` or `source()`
- `SELECT *` usage (schema instability risk)
- Inline subqueries without CTE wrappers

**`schema_coverage_checker.py`**
Parses `schema.yml` files and evaluates test coverage:
- Checks every `.sql` model has a `schema.yml` entry
- Validates presence of description, column definitions, and tests
- Computes per-model and overall coverage percentages
- Flags models below the 80% coverage threshold

**`lineage_builder.py`**
Builds a full model dependency graph from `dbt manifest.json`:
- Topological execution ordering (Kahn's algorithm)
- Upstream/downstream traversal (ancestor/descendant queries)
- Root model and leaf model identification
- Cycle detection

---

### Snowflake Optimisation Advisor

**`cluster_key_analyser.py`**
Analyses SQL query patterns to recommend Snowflake clustering keys:
- Extracts filter, join, and group-by column usage from query sets
- Scores columns by predicate usage (filter > join > group-by)
- Recommends top-N cluster key columns with estimated scan reduction
- Detects over-clustering (max key count enforcement)

**`query_profiler.py`**
Profiles Snowflake `query_history` records for performance issues:
- Full table scan detection (partition scan ratio analysis)
- SQL anti-pattern detection: `SELECT *`, Cartesian joins, functions on filter columns, `NOT IN` subqueries
- Long-execution and high-compilation-time flagging
- Priority ranking: HIGH/MEDIUM/LOW based on issue severity

**`warehouse_sizing_advisor.py`**
Recommends Snowflake warehouse configurations:
- Selects warehouse size based on P95 execution time, scan volume, and memory pressure
- Recommends min/max cluster counts for multi-cluster warehouses
- Detects upsize/downsize scenarios vs current configuration
- Calculates auto-suspend settings based on workload type (ETL vs interactive)

---

### Analytics Pipeline Orchestrator

**`dag_builder.py`**
Builds and executes dbt model DAGs:
- Parallel batch planning — groups models with no interdependencies into concurrent batches
- Critical path analysis using dynamic programming on the dependency graph
- dbt selector syntax support: `+model+`, `tag:finance`, single model selection
- Parallelism factor calculation (serial vs parallel runtime ratio)

**`incremental_strategy_selector.py`**
Selects optimal dbt incremental strategies per model profile:
- `append` for append-only event streams
- `delete+insert` for late-arriving data with configurable lookback windows
- `merge` for upsert and SCD Type 2 patterns
- Full refresh recommendation for small tables and full-replace patterns
- Generates ready-to-paste `{{ config(...) }}` dbt snippets with `incremental_predicates`

**`freshness_monitor.py`**
Evaluates dbt source freshness:
- Configurable warn/error thresholds per source table
- Age calculation from `loaded_at` timestamp
- Overall pipeline status rollup (FRESH/WARN/ERROR/UNKNOWN)
- Parses native dbt `source freshness` JSON output

---

### Data Transformation Validator

**`row_count_reconciler.py`**
Pre/post transformation row count validation:
- Configurable tolerance percentage (default 1%)
- Expected multiplier support for join fan-outs and aggregations
- Critical data loss detection (target = 0 rows)
- Multi-stage pipeline reconciliation with failure reporting

**`null_rate_tracker.py`**
Tracks column-level null rates across model versions:
- Regression detection when null rate increases beyond threshold (default 5pp)
- Critical alert when column transitions to 100% null
- Supports new column detection (no baseline available)
- Per-run comparison against historical baseline

**`grain_validator.py`**
Validates output grain integrity:
- Duplicate primary key detection across single and composite grain definitions
- Fan-out ratio calculation and flagging
- Critical grain violation detection (>10% duplicate rate)
- Grain cardinality consistency across model versions

---

## Running tests

```bash
pip install -r requirements.txt
pytest tests/ -v
```

Expected output: 90+ tests passing across all modules.

---

## Role alignment

This POC directly reinforces the technical requirements of the IO Associates dbt Analytics Engineering Specialist role:

| JD Requirement | Demonstrated By |
|---|---|
| dbt Core expertise + team mentoring | `model_validator.py` + test coverage showing deep dbt pattern knowledge |
| Snowflake optimisation | `cluster_key_analyser.py`, `query_profiler.py`, `warehouse_sizing_advisor.py` |
| Data modelling and transformation quality | `schema_coverage_checker.py`, `grain_validator.py`, `null_rate_tracker.py` |
| CI/CD and Git best practices | GitHub repo structure, test suite, documented interfaces |
| Data quality and governance | `row_count_reconciler.py`, freshness monitoring, null tracking |
| Analytics-ready dataset delivery | Layered model validation (stg/int/fct), lineage traversal |
