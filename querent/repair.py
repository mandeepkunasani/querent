"""Cheap, deterministic fixes for the most common SQL errors, tried before asking the model again."""
from __future__ import annotations

import difflib
import re

from .sqltext import IDENT, tokenize

PATTERNS = [
    ("column", r"no such column: ([\w.]+)"),
    ("column", r'column "?([\w.]+)"? does not exist'),
    ("table", r"no such table: ([\w.]+)"),
    ("table", r'relation "?([\w.]+)"? does not exist'),
    ("table", r"unknown table: (\w+)"),
    ("ambiguous", r"ambiguous column(?: name)?:? \"?(\w+)\"?"),
    ("ambiguous", r'column reference "(\w+)" is ambiguous'),
]


def heuristic_fix(sql: str, error: str, schema) -> str:
    if schema is None:
        return sql
    for kind, pat in PATTERNS:
        m = re.search(pat, error, re.I)
        if not m:
            continue
        bad = m.group(1)
        if kind == "table":
            hit = difflib.get_close_matches(bad.lower(), list(schema.tables), n=1, cutoff=0.6)
            return _swap(sql, bad.split(".")[-1], hit[0]) if hit else sql
        if kind == "column":
            table, _, col = bad.rpartition(".")
            pool = schema.tables[table].columns if table in schema.tables else [c for t in schema.tables.values() for c in t.columns]
            hit = difflib.get_close_matches(col.lower(), [c.name for c in pool], n=1, cutoff=0.6)
            return _swap(sql, col, hit[0]) if hit else sql
        if kind == "ambiguous":
            base = re.search(r"\bfrom\s+(\w+)", sql, re.I)
            if base and schema.tables.get(base.group(1)) and schema.tables[base.group(1)].col(bad):
                return re.sub(rf"(?<![\w.]){bad}\b", f"{base.group(1)}.{bad}", sql)
    return sql


def _swap(sql: str, old: str, new: str) -> str:
    out, last = [], 0
    for t in tokenize(sql):
        if t.kind == IDENT and t.text.lower() == old.lower():
            out.append(sql[last:t.pos] + new)
            last = t.pos + len(t.text)
    return "".join(out) + sql[last:]
