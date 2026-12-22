"""The Querent pipeline: introspect, retrieve, draft, check, dry run, execute, repair."""
from __future__ import annotations

import math
import re
import time
from collections import Counter
from dataclasses import dataclass, field

from . import guard
from .datasource import DataSource, QueryError
from .llm import Context, LLMError, OfflineLLM
from .planner import OfflinePlanner

WORD = re.compile(r"[a-z0-9]+")


class ExampleIndex:
    """BM25 over example questions, used to pick few-shot examples for the model."""

    def __init__(self, examples: list[dict], k1: float = 1.4, b: float = 0.75):
        self.examples = examples
        self.docs = [WORD.findall(e["question"].lower()) for e in examples]
        self.k1, self.b = k1, b
        self.avg = sum(map(len, self.docs)) / max(len(self.docs), 1)
        df = Counter(w for d in self.docs for w in set(d))
        n = len(self.docs)
        self.idf = {w: math.log(1 + (n - f + 0.5) / (f + 0.5)) for w, f in df.items()}

    def search(self, question: str, k: int = 3) -> list[dict]:
        q = WORD.findall(question.lower())
        scored = []
        for ex, doc in zip(self.examples, self.docs):
            tf = Counter(doc)
            s = sum(self.idf.get(w, 0) * tf[w] * (self.k1 + 1) / (tf[w] + self.k1 * (1 - self.b + self.b * len(doc) / self.avg))
                    for w in q if w in tf)
            if s > 0:
                scored.append((s, ex))
        return [ex for _, ex in sorted(scored, key=lambda x: -x[0])[:k]]


def suggest_chart(columns: list[str], rows: list[list]) -> dict:
    if not rows:
        return {"type": "empty"}
    num = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)
    if len(rows) == 1 and len(columns) == 1 and num(rows[0][0]):
        return {"type": "kpi", "label": columns[0], "value": rows[0][0]}
    if len(columns) >= 2 and all(num(r[-1]) for r in rows) and len(rows) <= 60:
        first = [str(r[0]) for r in rows]
        if all(re.fullmatch(r"\d{4}(-\d{2})?(-\d{2})?", f) for f in first) and len(rows) > 2:
            return {"type": "line", "x": columns[0], "y": columns[-1]}
        if len(rows) <= 25:
            return {"type": "bar", "x": columns[0], "y": columns[-1]}
    return {"type": "table"}


@dataclass
class Answer:
    question: str
    ok: bool = False
    sql: str = ""
    columns: list[str] = field(default_factory=list)
    rows: list[list] = field(default_factory=list)
    chart: dict = field(default_factory=dict)
    trace: list[dict] = field(default_factory=list)
    error: str | None = None
    attempts: int = 0
    provider: str = ""
    notes: list[str] = field(default_factory=list)
    elapsed_ms: float = 0.0

    def step(self, name: str, status: str, detail: str = "", t0: float | None = None):
        self.trace.append({"step": name, "status": status, "detail": detail,
                           "ms": round((time.perf_counter() - t0) * 1000, 1) if t0 else None})


class Agent:
    def __init__(self, source: DataSource, llm=None, glossary: dict | None = None, examples: list[dict] | None = None,
                 *, max_rows: int = 500, max_repairs: int = 2, allow_writes: bool = False, timeout_s: float = 10.0):
        self.source = source
        self.llm = llm or OfflineLLM()
        self.glossary = glossary or {}
        self.examples = ExampleIndex(examples or [])
        self.max_rows, self.max_repairs = max_rows, max_repairs
        self.allow_writes, self.timeout_s = allow_writes, timeout_s

    def ask(self, question: str) -> Answer:
        start = time.perf_counter()
        a = Answer(question=question, provider=self.llm.name)
        t0 = time.perf_counter()
        schema = self.source.schema()
        a.step("introspect", "ok", f"{len(schema.tables)} tables, {schema.dialect}", t0)

        t0 = time.perf_counter()
        shots = self.examples.search(question, 3)
        a.step("retrieve", "ok", f"{len(shots)} similar examples", t0)
        planner = OfflinePlanner(schema, self.glossary)
        ctx = Context(schema.render(), schema.dialect, self.glossary, shots, planner)

        t0 = time.perf_counter()
        try:
            sql = self.llm.generate(question, ctx)
        except LLMError as e:
            a.step("draft", "fail", str(e), t0)
            a.error = str(e)
            a.elapsed_ms = (time.perf_counter() - start) * 1000
            return a
        a.step("draft", "ok", f"SQL from {self.llm.name}", t0)

        known = set(schema.tables)
        while True:
            a.attempts += 1
            err = self._try(a, sql, known)
            if err is None:
                break
            if a.attempts > self.max_repairs:
                a.error = err
                break
            t0 = time.perf_counter()
            try:
                new_sql = self.llm.repair(question, sql, err, ctx)
            except LLMError as e:
                a.step("repair", "fail", str(e), t0)
                a.error = err
                break
            a.step("repair", "ok", f"attempt {a.attempts + 1}: rewrote the query after: {err}", t0)
            sql = new_sql
        a.elapsed_ms = round((time.perf_counter() - start) * 1000, 1)
        return a

    def run_sql(self, sql: str, question: str = "(hand-written SQL)") -> Answer:
        a = Answer(question=question, provider="manual")
        start = time.perf_counter()
        a.attempts = 1
        err = self._try(a, sql, set(self.source.schema().tables))
        if err:
            a.error = err
        a.elapsed_ms = round((time.perf_counter() - start) * 1000, 1)
        return a

    def _try(self, a: Answer, sql: str, known: set[str]) -> str | None:
        t0 = time.perf_counter()
        g = guard.check(sql, known, allow_writes=self.allow_writes, max_rows=self.max_rows)
        a.sql = g.sql
        if not g.ok:
            a.step("check", "fail", "; ".join(g.errors), t0)
            return "; ".join(g.errors)
        a.step("check", "ok", "read-only, one statement" + (f", LIMIT {self.max_rows} added" if g.limited else ""), t0)
        t0 = time.perf_counter()
        try:
            plan = self.source.explain(g.sql)
            a.step("dry run", "ok", (plan[0] if plan else "plan ok")[:120], t0)
        except QueryError as e:
            a.step("dry run", "fail", str(e), t0)
            return str(e)
        t0 = time.perf_counter()
        try:
            res = self.source.execute(g.sql, self.timeout_s)
        except QueryError as e:
            a.step("execute", "fail", str(e), t0)
            return str(e)
        a.columns, a.rows = res.columns, res.rows
        a.chart = suggest_chart(res.columns, res.rows)
        a.ok = True
        a.step("execute", "ok", f"{len(res.rows)} rows in {res.elapsed_ms:.1f} ms", t0)
        return None
