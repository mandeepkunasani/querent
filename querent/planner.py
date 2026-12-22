"""Offline planner: turns a question into SQL with no model and no API key.

It reads only the introspected schema, the sampled column values and the
business glossary, so it works on any database with readable names. It is a
baseline: good on direct questions, honest about the ones it cannot parse.
"""
from __future__ import annotations

import re
from collections import deque
from dataclasses import dataclass, field

from .datasource import Schema, Table

MONTHS = {m: i for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july", "august",
                                       "september", "october", "november", "december"], 1)}
MONTHS.update({k[:3]: v for k, v in list(MONTHS.items())})
SYNONYMS = {"shop": "store", "shops": "stores", "outlet": "store", "outlets": "stores", "client": "customer",
            "clients": "customers", "buyer": "customer", "buyers": "customers", "price": "unit price",
            "tier": "loyalty tier", "payment method": "method", "payment methods": "method", "sale": "order"}
AGG_WORDS = {"average": "AVG", "avg": "AVG", "mean": "AVG", "total": "SUM", "sum": "SUM",
             "highest": "MAX", "maximum": "MAX", "max": "MAX", "lowest": "MIN", "minimum": "MIN", "min": "MIN"}
LABEL_COLS = ("name", "full_name", "title", "label")


class PlanError(Exception):
    pass


@dataclass
class Plan:
    base: str
    select: list[str] = field(default_factory=list)
    where: list[str] = field(default_factory=list)
    group: list[str] = field(default_factory=list)
    having: list[str] = field(default_factory=list)
    order: list[str] = field(default_factory=list)
    limit: int | None = None
    tables: set[str] = field(default_factory=set)
    notes: list[str] = field(default_factory=list)


def singular(w: str) -> str:
    if w.endswith("ies"):
        return w[:-3] + "y"
    if w.endswith("ses"):
        return w[:-2]
    if w.endswith("s") and not w.endswith("ss"):
        return w[:-1]
    return w


class OfflinePlanner:
    def __init__(self, schema: Schema, glossary: dict | None = None):
        self.s = schema
        self.glossary = glossary or {}
        self.pg = schema.dialect == "postgres"
        self.table_words: dict[str, str] = {}
        self.col_words: dict[str, tuple[str, str]] = {}
        self.values: list[tuple[str, str, str, object]] = []  # (phrase, table, col, value)
        self.graph: dict[str, list[tuple[str, str, str, str]]] = {t: [] for t in schema.tables}
        for t in sorted(schema.tables.values(), key=lambda t: t.rows):
            for w in {t.name, singular(t.name), t.name.replace("_", " "), singular(t.name).replace("_", " ")}:
                self.table_words[w] = t.name
            for c in t.columns:
                phrase = c.name.replace("_", " ")
                for cand in {phrase, re.sub(r"^is ", "", phrase), re.sub(r" (on|at|id)$", "", phrase)}:
                    self.col_words.setdefault(cand, (t.name, c.name))
                for v in c.samples:
                    if isinstance(v, str) and len(v) > 1:
                        self.values.append((v.lower().replace("_", " "), t.name, c.name, v))
            cols = [c.name for c in t.columns]
            for fk in sorted(t.fks, key=lambda f: cols.index(f.column) if f.column in cols else 99):
                if fk.ref_table in self.graph:
                    self.graph[t.name].append((fk.ref_table, fk.column, fk.ref_table, fk.ref_column))
                    self.graph[fk.ref_table].append((t.name, fk.ref_column, t.name, fk.column))
        self.values.sort(key=lambda x: -len(x[0]))

    # ---------- helpers ----------
    def q(self, ident: str) -> str:
        return ident

    def label(self, table: str) -> str:
        t = self.s.tables[table]
        for name in LABEL_COLS:
            if t.col(name):
                return f"{table}.{name}"
        text = next((c.name for c in t.columns if "TEXT" in c.type or "CHAR" in c.type), None)
        return f"{table}.{text or t.columns[0].name}"

    def pk(self, table: str) -> str:
        t = self.s.tables[table]
        c = next((c.name for c in t.columns if c.pk), t.columns[0].name)
        return f"{table}.{c}"

    def date_col(self, table: str) -> str | None:
        seen, queue = {table}, deque([table])
        while queue:
            cur = queue.popleft()
            for c in self.s.tables[cur].columns:
                if "DATE" in c.type or "TIME" in c.type:
                    return f"{cur}.{c.name}"
            for nxt, *_ in self.graph[cur]:
                # walk only to parents (tables this one points at), never down to children
                if nxt not in seen and any(fk.ref_table == nxt for fk in self.s.tables[cur].fks):
                    seen.add(nxt)
                    queue.append(nxt)
        return None

    def path(self, a: str, b: str) -> list[tuple[str, str, str, str]]:
        if a == b:
            return []
        prev: dict[str, tuple] = {a: None}
        queue = deque([a])
        while queue:
            cur = queue.popleft()
            for nxt, lcol, _, rcol in self.graph[cur]:
                if nxt not in prev:
                    prev[nxt] = (cur, lcol, rcol)
                    if nxt == b:
                        queue.clear()
                        break
                    queue.append(nxt)
        if b not in prev:
            raise PlanError(f"no join path from {a} to {b}")
        steps, node = [], b
        while prev[node]:
            cur, lcol, rcol = prev[node]
            steps.append((cur, lcol, node, rcol))
            node = cur
        return steps[::-1]

    def find_table(self, text: str) -> str | None:
        words = text.split()
        for n in (3, 2, 1):
            for i in range(len(words) - n + 1):
                w = " ".join(words[i:i + n])
                w = SYNONYMS.get(w, w)
                if w in self.table_words:
                    return self.table_words[w]
        return None

    def find_col(self, text: str, numeric: bool | None = None) -> tuple[str, str] | None:
        words = text.split()
        for n in (3, 2, 1):
            for i in range(len(words) - n + 1):
                w = " ".join(words[i:i + n])
                w = SYNONYMS.get(w, w)
                hit = self.col_words.get(w) or self.col_words.get(singular(w))
                if hit:
                    col = self.s.tables[hit[0]].col(hit[1])
                    is_num = any(k in col.type for k in ("INT", "NUM", "REAL", "DEC", "DOUBLE", "FLOAT"))
                    if numeric is None or is_num == numeric:
                        if not (numeric and (col.pk or col.name.endswith("_id"))):
                            return hit
        return None

    def lit(self, v) -> str:
        if isinstance(v, str):
            return "'" + v.replace("'", "''") + "'"
        return str(v)

    def bool_true(self) -> str:
        return "TRUE" if self.pg else "1"

    def bucket(self, col: str, unit: str) -> str:
        if self.pg:
            return f"to_char({col}, '{'YYYY-MM' if unit == 'month' else 'YYYY'}')"
        return f"substr({col}, 1, {7 if unit == 'month' else 4})"

    # ---------- main ----------
    def plan(self, question: str) -> str:
        q = " " + re.sub(r"[^a-z0-9 _.-]", " ", question.lower()) + " "
        q = re.sub(r"\s+", " ", q)
        for k, v in SYNONYMS.items():
            q = re.sub(rf" {k} ", f" {v} ", q)
        q = re.sub(r"\b(\w+) \1\b", r"\1", q)
        p = Plan(base="")

        # value filters (longest phrases first, each span used once)
        filters: list[tuple[str, str, object]] = []
        taken = q
        for phrase, t, c, v in self.values:
            if f" {phrase} " in taken:
                filters.append((t, c, v))
                taken = taken.replace(f" {phrase} ", " # ", 1)
        if " not cancelled " in q or " excluding cancelled " in q:
            filters = [f for f in filters if f[2] != "cancelled"]
            p.where.append("orders.status <> 'cancelled'")
            p.tables.add("orders")
        # boolean flags like is_organic
        for t in self.s.tables.values():
            for c in t.columns:
                if c.name.startswith("is_") and f" {c.name[3:]} " in q:
                    neg = re.search(rf" (non|not) {c.name[3:]} ", q)
                    p.where.append(f"{t.name}.{c.name} = {'FALSE' if self.pg else '0'}" if neg else f"{t.name}.{c.name} = {self.bool_true()}")
                    p.tables.add(t.name)

        top = re.search(r" top (\d+) ", q) or re.search(r" (\d+) (?:best|biggest|largest|most) ", q)
        limit = int(top.group(1)) if top else None
        superlative = re.search(r" (which|what) .* (most|highest|largest|biggest|best|least|lowest|fewest) ", q)

        # metric
        metric, metric_table = None, None
        for term, g in self.glossary.items():
            names = [term] + g.get("aliases", [])
            if any(f" {n} " in q for n in names):
                metric, metric_table = g["sql"], g["table"]
                if g.get("filter"):
                    p.where.append(g["filter"])
                    p.tables.update(re.findall(r"([a-z_]+)\.", g["filter"]))
                p.tables.update(re.findall(r"([a-z_]+)\.", g["sql"]))
                p.notes.append(f"'{term}' from glossary: {g.get('means', '')}")
                break
        count_m = re.search(r" (?:how many|number of|count of|count) (.*)", q)
        agg_m = re.search(r" (average|avg|mean|total|sum of|sum|highest|maximum|max|lowest|minimum|min) (.*)", q)
        counted = None
        if metric is None and agg_m:
            fn = AGG_WORDS[agg_m.group(1).split()[0]]
            col = self.find_col(agg_m.group(2), numeric=True)
            if col:
                metric, metric_table = f"{fn}({col[0]}.{col[1]})", col[0]
                if fn == "AVG":
                    metric = f"ROUND({metric}, 2)"
        if metric is None and (count_m or superlative and re.search(r" (most|fewest) ", q)):
            counted = self.find_table(count_m.group(1)) if count_m else None
            if counted is None and superlative:
                after = q.split(superlative.group(2), 1)[1]
                counted = self.find_table(after)
            if counted:
                metric_table = counted
                metric = "COUNT(*)"

        # grouping
        group_expr, group_table = None, None
        gm = re.search(r" (?:by|per|for each|each|in each|across|for every) ([a-z_ ]+?)(?: in | for | with | during |$| and )", q + " ")
        if re.search(r" (monthly|by month|per month|each month|month by month|month wise) ", q):
            group_expr = "month"
        elif re.search(r" (yearly|by year|per year|each year) ", q):
            group_expr = "year"
        elif superlative:
            subject = q.split(superlative.group(1), 1)[1].split(superlative.group(2))[0]
            gt = self.find_col(subject, numeric=False) if not self.find_table(subject) else None
            group_table = None if gt else self.find_table(subject)
            group_expr = f"{gt[0]}.{gt[1]}" if gt else (self.label(group_table) if group_table else None)
            if gt:
                group_table = gt[0]
            limit = limit or 1
        elif gm:
            target = gm.group(1).strip()
            if top and metric is not None:
                # "top 5 products by revenue": the grouped entity comes before "by"
                head = q.split(" by ")[0]
                group_table = self.find_table(head.split(f"top {limit}")[-1])
                if group_table:
                    group_expr = self.label(group_table)
            if group_expr is None:
                col = self.find_col(target, numeric=False)
                tab = self.find_table(target)
                if col and (not tab or col[1] != "id"):
                    group_table, group_expr = col[0], f"{col[0]}.{col[1]}"
                elif tab:
                    group_table, group_expr = tab, self.label(tab)
        elif top:
            head = q.split(f"top {limit}")[-1]
            group_table = self.find_table(head)
            if group_table and metric is not None:
                group_expr = self.label(group_table)

        if group_expr is None and metric is not None and " with " in q:
            # "stores with revenue over 500000": group by the subject before "with"
            subject = self.find_table(q.split(" with ")[0])
            if subject and subject != metric_table:
                group_table, group_expr = subject, self.label(subject)

        if metric is None and group_expr and counted is None:
            # "orders by channel" means count per channel
            counted = self.find_table(q.split(" by ")[0]) if " by " in q else None
            metric_table = counted or group_table
            metric = "COUNT(*)"

        # plain listing
        if metric is None:
            listed = self.find_table(q)
            if not listed:
                listed = next(iter({f[0] for f in filters}), None)
            if not listed:
                raise PlanError("I could not tell which table the question is about")
            p.base = listed
            t = self.s.tables[listed]
            cols = [f"{listed}.{c.name}" for c in t.columns if not c.pk and not c.name.endswith("_id")][:5]
            p.select = cols or [f"{listed}.*"]
            p.limit = limit or 50
            sort = self.find_col(q.split(" by ")[-1], numeric=True) if re.search(r" (sorted|ordered|order) by ", q) else None
            if re.search(r" (most expensive|priciest|cheapest) ", q):
                sort = self.find_col("price", numeric=True)
                p.order.append(f"{sort[0]}.{sort[1]} {'ASC' if 'cheapest' in q else 'DESC'}")
            elif sort:
                p.order.append(f"{sort[0]}.{sort[1]} DESC")
        else:
            p.base = metric_table
            if metric == "COUNT(*)" and (filters or group_table or p.tables - {metric_table}):
                metric = f"COUNT(DISTINCT {self.pk(metric_table)})"
            alias = self._alias(metric, counted)
            if group_expr in ("month", "year"):
                dc = self.date_col(metric_table)
                if not dc:
                    raise PlanError("no date column to group by")
                group_expr = self.bucket(dc, group_expr)
                p.tables.add(dc.split(".")[0])
                p.select = [f"{group_expr} AS period", f"{metric} AS {alias}"]
                p.group = [group_expr]
                p.order = [f"{group_expr} ASC"]
            elif group_expr:
                if group_table:
                    p.tables.add(group_table)
                gname = group_expr.split(".")[-1]
                p.select = [f"{group_expr} AS {gname if gname not in LABEL_COLS else group_table.rstrip('s') if not group_table.endswith('ies') else group_table[:-3] + 'y'}", f"{metric} AS {alias}"]
                p.group = [self.pk(group_table), group_expr] if group_table and group_expr == self.label(group_table) and group_expr.split(".")[-1] in LABEL_COLS else [group_expr]
                asc = superlative and superlative.group(2) in ("least", "lowest", "fewest")
                p.order = [f"{alias} {'ASC' if asc else 'DESC'}"]
                p.limit = limit
            else:
                p.select = [f"{metric} AS {alias}"]
            cmp = re.search(r" (more than|over|above|at least|fewer than|less than|under|below) (\d+(?:\.\d+)?) ", q)
            if cmp and p.group:
                op = {"more than": ">", "over": ">", "above": ">", "at least": ">=", "fewer than": "<", "less than": "<", "under": "<", "below": "<"}[cmp.group(1)]
                p.having.append(f"{metric} {op} {cmp.group(2)}")

        # date filters
        years = re.findall(r" (20\d\d) ", q)
        month = next((MONTHS[w] for w in q.split() if w in MONTHS and w != "may" or (w == "may" and years)), None)
        if years:
            dc = self.date_col(p.base)
            if dc:
                y = int(years[0])
                if month:
                    nm, ny = (month % 12) + 1, y + (month == 12)
                    lo, hi = f"{y}-{month:02d}-01", f"{ny}-{nm:02d}-01"
                else:
                    lo, hi = f"{y}-01-01", f"{y + 1}-01-01"
                p.where += [f"{dc} >= '{lo}'", f"{dc} < '{hi}'"]
                p.tables.add(dc.split(".")[0])
        for t, c, v in filters:
            p.where.append(f"{t}.{c} = {self.lit(v)}")
            p.tables.add(t)
        return self.render(p)

    def _alias(self, metric: str, counted: str | None) -> str:
        for term, g in self.glossary.items():
            if g["sql"] == metric:
                return term.replace(" ", "_")
        if metric.startswith("COUNT"):
            return f"{counted}_count" if counted else "count"
        m = re.match(r"(?:ROUND\()?(\w+)\((\w+)\.(\w+)\)", metric)
        return f"{m.group(1).lower()}_{m.group(3)}" if m else "value"

    def render(self, p: Plan) -> str:
        joins, joined = [], {p.base}
        for t in sorted(p.tables - {p.base}):
            for a, lcol, b, rcol in self.path(p.base, t):
                if b not in joined:
                    joins.append(f"JOIN {b} ON {b}.{rcol} = {a}.{lcol}")
                    joined.add(b)
        sql = "SELECT " + ", ".join(p.select) + f"\nFROM {p.base}"
        if joins:
            sql += "\n" + "\n".join(joins)
        if p.where:
            sql += "\nWHERE " + "\n  AND ".join(dict.fromkeys(p.where))
        if p.group:
            sql += "\nGROUP BY " + ", ".join(p.group)
        if p.having:
            sql += "\nHAVING " + " AND ".join(p.having)
        if p.order:
            sql += "\nORDER BY " + ", ".join(p.order)
        if p.limit:
            sql += f"\nLIMIT {p.limit}"
        return sql
