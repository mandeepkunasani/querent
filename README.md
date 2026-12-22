<div align="center">

# *Q*uerent

**Ask your database in plain English. Get checked, read-only SQL, a chart and the rows.**

PostgreSQL · SQLite · runs offline with no API key · Claude when you add one

<sub>Developed by <b>Mandeep Kunasani</b> · Support: <a href="mailto:mandeepkunasani@gmail.com">mandeepkunasani@gmail.com</a> · 9573462444</sub>

</div>

---

Querent is a Text-to-SQL agent. You type *"Top 5 products by revenue"*, and it reads the schema, picks similar worked examples, drafts the SQL, checks it, dry-runs it with `EXPLAIN`, and only then executes it on a read-only connection. If the database rejects the query, Querent repairs it and tries again. Every step is shown in the UI as a row of ink stamps, so you can see exactly what happened.

## What it does

| | |
|---|---|
| **Schema introspection** | Tables, columns, types, primary and foreign keys, row counts and sampled category values, from SQLite or PostgreSQL. |
| **Business glossary** | Terms like *revenue* or *average order value* map to one agreed SQL definition, so answers stay consistent. |
| **Few-shot retrieval** | A small BM25 index (written from scratch) picks the worked examples closest to each question. |
| **SQL generation** | Claude through the official Anthropic SDK, or the built-in offline planner that works from the schema alone. |
| **Static checks** | Own SQL lexer, so comments and strings can't hide keywords. One statement only; SELECT/WITH only; no DDL, DML, `ATTACH`, `PRAGMA`, `COPY`, `pg_sleep()` and friends; unknown tables rejected; a row LIMIT added or tightened. |
| **Dry run** | `EXPLAIN` (Postgres) or `EXPLAIN QUERY PLAN` (SQLite) before execution. |
| **Read-only execution** | SQLite opened with `mode=ro` + `query_only`; Postgres in a `READ ONLY` transaction with `statement_timeout`, always rolled back. |
| **Self-correction** | Deterministic fixes for common errors (misspelt column or table, ambiguous column), then the model is asked again with the error. |
| **Results** | Hand-drawn SVG bar and line charts, KPI numbers, a ledger table, CSV download. |
| **History** | Every question and SQL kept, with stars. Click to rerun. |
| **Evaluation** | 30 questions with gold SQL. A prediction passes when it returns the same rows. |

## How it works

```mermaid
flowchart LR
    Q([Question]) --> I[Introspect schema]
    I --> R[Retrieve similar examples<br/>BM25]
    R --> D[Draft SQL<br/>Claude or offline planner]
    D --> C{Static checks<br/>read-only, one statement,<br/>known tables, LIMIT}
    C -- fail --> F[Repair]
    C -- pass --> E[Dry run<br/>EXPLAIN]
    E -- fail --> F
    E -- pass --> X[Execute<br/>read-only, timeout]
    X -- fail --> F
    F --> C
    X -- rows --> V[Chart + table + history]
```

## Accuracy

Execution accuracy on the built-in eval set (`querent eval`), Monsoon Market sample data:

| Provider | SQLite | PostgreSQL |
|---|---|---|
| Offline planner (no key) | **93.3%** (28/30) | **93.3%** (28/30) |
| Claude | run `querent --llm claude eval` with `ANTHROPIC_API_KEY` set | same |

The offline planner is a deterministic baseline. It misses two questions that need a nested aggregate or a ratio ("orders with more than 3 items", "share of revenue from organic products"); those are kept in the set on purpose, so the number stays honest. The eval set was written for this sample, so treat 93% as a regression check, not a benchmark.

## Quick start

```bash
pip install -e ".[postgres,claude]"
querent serve                      # http://127.0.0.1:8040, builds the sample SQLite DB on first run
querent ask "Which store has the highest revenue?"
querent eval
```

With Docker and PostgreSQL:

```bash
docker compose up --build          # Postgres + sample data + Querent on :8040
```

Your own database:

```bash
querent --db postgresql://user:pass@host:5432/shop serve
querent --db ./my.sqlite ask "How many users signed up in 2026?"
```

### Using Claude

```bash
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
export ANTHROPIC_API_KEY=...       # Querent switches to Claude when a key is set
querent --llm claude ask "Cancellation rate by channel"
```

| Variable | Default | Meaning |
|---|---|---|
| `QUERENT_DB` | built-in sample | SQLite path or `postgresql://` URL |
| `QUERENT_LLM` | `claude` if a key is set, else `offline` | provider |
| `QUERENT_MODEL` | `claude-opus-5-6` | Claude model |
| `QUERENT_EFFORT` | `medium` | Claude effort level |
| `QUERENT_MAX_ROWS` | `500` | LIMIT added to every query |
| `QUERENT_ALLOW_WRITES` | off | set to `1` to allow INSERT/UPDATE/DELETE (DDL stays blocked) |
| `QUERENT_HOME` | `~/.querent` | sample DB and history |

Claude requests use server-side refusal fallbacks (`fallbacks: "default"`), and a declined request is reported as "not answered" instead of guessing.

## API

| Method | Path | |
|---|---|---|
| `POST` | `/api/ask` | `{"question": "..."}` → SQL, rows, chart, step trace |
| `POST` | `/api/sql` | `{"sql": "..."}` → same checks, dry run and execution |
| `GET` | `/api/schema` | tables, keys, samples, glossary |
| `GET` | `/api/history` | recent questions (`?starred=true`) |
| `POST` | `/api/history/{id}/star` | star or unstar |
| `POST` | `/api/eval` | run the eval set |
| `GET` | `/api/info` | database, dialect, provider, credit |

## The sample: Monsoon Market

A made-up grocery chain across eight Indian cities (Chennai, Bengaluru, Hyderabad, Vijayawada, Mumbai, Pune, Delhi, Kolkata): 8 tables, about 23,000 rows of stores, products, customers, orders, order lines and UPI/card/cash payments over 2025 and 2026. Generated from a fixed seed (`querent sample <target>`), so every run sees the same data.

## Project layout

```
querent/
  sqltext.py     SQL lexer (comments, strings, dollar quotes, quoted names)
  guard.py       static safety checks and LIMIT rewriting
  datasource.py  SQLite and PostgreSQL: introspection, EXPLAIN, read-only execution
  planner.py     offline schema-driven planner
  llm.py         providers: offline and Claude
  repair.py      deterministic error fixes
  agent.py       pipeline, BM25 example retrieval, chart choice
  evals.py       execution-accuracy scoring
  store.py       query history
  server.py      FastAPI app
  web/           the UI (plain HTML, CSS and JS, no build step)
tests/           guard, agent, repair loop, API, Postgres (with QUERENT_TEST_PG)
```

## Tests

```bash
pip install -e ".[dev]"
pytest -q                                            # SQLite
QUERENT_TEST_PG=postgresql://... pytest -q           # adds PostgreSQL
```

CI runs both against a Postgres 16 service, checks the eval stays at or above 90%, and builds the Docker image.

---

<div align="center">

**Developed by Mandeep Kunasani**<br>
Support: [mandeepkunasani@gmail.com](mailto:mandeepkunasani@gmail.com) · 9573462444<br>
<sub>MIT License</sub>

</div>
