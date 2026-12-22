"""Execution-accuracy evaluation: a prediction counts when it returns the same rows as the gold SQL."""
from __future__ import annotations

import json
import time
from collections import Counter
from importlib import resources

from .agent import Agent


def load(name: str) -> list[dict]:
    return json.loads(resources.files("querent").joinpath("data", name).read_text())


def _norm(v):
    if isinstance(v, bool):
        return str(int(v))
    if isinstance(v, (int, float)):
        return f"{float(v):.2f}"
    return str(v)


def _rows(rows, subset_cols: bool):
    return [tuple(sorted(_norm(v) for v in r)) for r in rows]


def same(gold_rows, pred_rows, ordered: bool, subset_cols: bool) -> bool:
    if len(gold_rows) != len(pred_rows):
        return False
    g = _rows(gold_rows, subset_cols)
    if subset_cols:
        # the prediction may show extra columns; every gold value must appear in its row
        p = [set(_norm(v) for v in r) for r in pred_rows]
        if ordered:
            return all(set(gr) <= pr for gr, pr in zip(g, p))
        left = list(p)
        for gr in g:
            hit = next((i for i, pr in enumerate(left) if set(gr) <= pr), None)
            if hit is None:
                return False
            left.pop(hit)
        return True
    p = _rows(pred_rows, subset_cols)
    return g == p if ordered else Counter(g) == Counter(p)


def run(agent: Agent, items: list[dict] | None = None) -> dict:
    items = items or load("evalset.json")
    dialect = agent.source.dialect
    results, passed, t0 = [], 0, time.perf_counter()
    for it in items:
        gold_sql = it.get(f"sql_{dialect}", it["sql"])
        gold = agent.source.execute(gold_sql)
        ans = agent.ask(it["question"])
        ordered = "order by" in gold_sql.lower() and not it.get("unordered")
        ok = ans.ok and same(gold.rows, ans.rows, ordered, it.get("subset_cols", False))
        passed += ok
        results.append({"id": it["id"], "question": it["question"], "pass": ok, "sql": ans.sql,
                        "error": ans.error, "attempts": ans.attempts, "ms": ans.elapsed_ms})
    n = len(items)
    return {"provider": agent.llm.name, "dialect": dialect, "total": n, "passed": passed,
            "accuracy": round(100 * passed / n, 1) if n else 0.0,
            "repaired": sum(1 for r in results if r["attempts"] > 1 and r["pass"]),
            "seconds": round(time.perf_counter() - t0, 2), "results": results}
