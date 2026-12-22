"""Database access: introspection, dry runs and read-only execution."""
from __future__ import annotations

import re
import sqlite3
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class Column:
    name: str
    type: str
    pk: bool = False
    samples: list[Any] = field(default_factory=list)  # small set of distinct values for text columns


@dataclass
class ForeignKey:
    column: str
    ref_table: str
    ref_column: str


@dataclass
class Table:
    name: str
    columns: list[Column]
    fks: list[ForeignKey] = field(default_factory=list)
    rows: int = 0

    def col(self, name: str) -> Column | None:
        return next((c for c in self.columns if c.name.lower() == name.lower()), None)


@dataclass
class Schema:
    dialect: str
    tables: dict[str, Table]

    def to_dict(self) -> dict:
        return {"dialect": self.dialect, "tables": [asdict(t) for t in self.tables.values()]}

    def render(self, only: list[str] | None = None) -> str:
        """Compact DDL-like text for prompts."""
        out = []
        for t in self.tables.values():
            if only and t.name not in only:
                continue
            cols = []
            for c in t.columns:
                bit = f"  {c.name} {c.type}{' PRIMARY KEY' if c.pk else ''}"
                if c.samples:
                    bit += "  -- e.g. " + ", ".join(repr(s) for s in c.samples[:6])
                cols.append(bit)
            for fk in t.fks:
                cols.append(f"  FOREIGN KEY ({fk.column}) REFERENCES {fk.ref_table}({fk.ref_column})")
            out.append(f"TABLE {t.name} ({t.rows} rows)\n" + "\n".join(cols))
        return "\n\n".join(out)


class QueryError(Exception):
    pass


@dataclass
class Result:
    columns: list[str]
    rows: list[list[Any]]
    elapsed_ms: float


class DataSource:
    dialect = "sql"
    name = "db"

    def schema(self, refresh: bool = False) -> Schema: ...
    def explain(self, sql: str) -> list[str]: ...
    def execute(self, sql: str, timeout_s: float = 10.0) -> Result: ...


class SQLiteSource(DataSource):
    dialect = "sqlite"

    def __init__(self, path: str | Path, name: str | None = None):
        self.path = Path(path)
        self.name = name or self.path.stem
        self._schema: Schema | None = None

    def _connect(self) -> sqlite3.Connection:
        # mode=ro: the connection itself cannot write, whatever SQL reaches it
        conn = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True, check_same_thread=False)
        conn.execute("PRAGMA query_only = ON")
        return conn

    def schema(self, refresh: bool = False) -> Schema:
        if self._schema and not refresh:
            return self._schema
        conn = self._connect()
        try:
            names = [r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
            tables = {}
            for n in names:
                cols = [Column(r[1], (r[2] or "TEXT").upper(), bool(r[5])) for r in conn.execute(f'PRAGMA table_info("{n}")')]
                fks = [ForeignKey(r[3], r[2], r[4]) for r in conn.execute(f'PRAGMA foreign_key_list("{n}")')]
                rows = conn.execute(f'SELECT COUNT(*) FROM "{n}"').fetchone()[0]
                for c in cols:
                    if "CHAR" in c.type or "TEXT" in c.type:
                        c.samples = _samples(conn, n, c.name)
                tables[n] = Table(n, cols, fks, rows)
        finally:
            conn.close()
        self._schema = Schema("sqlite", tables)
        return self._schema

    def explain(self, sql: str) -> list[str]:
        conn = self._connect()
        try:
            return [str(r[-1]) for r in conn.execute("EXPLAIN QUERY PLAN " + sql)]
        except sqlite3.Error as e:
            raise QueryError(str(e)) from e
        finally:
            conn.close()

    def execute(self, sql: str, timeout_s: float = 10.0) -> Result:
        conn = self._connect()
        deadline = time.monotonic() + timeout_s
        conn.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 10_000)
        t0 = time.perf_counter()
        try:
            cur = conn.execute(sql)
            rows = [list(r) for r in cur.fetchall()]
            cols = [d[0] for d in cur.description or []]
        except sqlite3.OperationalError as e:
            if "interrupted" in str(e):
                raise QueryError(f"query took longer than {timeout_s:g}s and was stopped") from e
            raise QueryError(str(e)) from e
        except sqlite3.Error as e:
            raise QueryError(str(e)) from e
        finally:
            conn.close()
        return Result(cols, rows, (time.perf_counter() - t0) * 1000)


def _samples(conn, table: str, col: str) -> list:
    rows = conn.execute(f'SELECT DISTINCT "{col}" FROM "{table}" WHERE "{col}" IS NOT NULL LIMIT 21').fetchall()
    vals = [r[0] for r in rows]
    if len(vals) > 20:
        return []  # free text or ids, not a category
    if any(isinstance(v, str) and len(v) > 40 for v in vals):
        return []
    return sorted(vals, key=str)


class PostgresSource(DataSource):
    dialect = "postgres"

    def __init__(self, url: str, name: str = "postgres", schema_name: str = "public"):
        import psycopg  # optional dependency
        self._psycopg = psycopg
        self.url = url
        self.name = name
        self.schema_name = schema_name
        self._schema: Schema | None = None

    def _connect(self, timeout_s: float = 10.0):
        conn = self._psycopg.connect(self.url, autocommit=False)
        with conn.cursor() as cur:
            cur.execute("SET TRANSACTION READ ONLY")
            cur.execute(f"SET LOCAL statement_timeout = {int(timeout_s * 1000)}")
        return conn

    def schema(self, refresh: bool = False) -> Schema:
        if self._schema and not refresh:
            return self._schema
        conn = self._connect()
        try:
            cur = conn.cursor()
            s = self.schema_name
            cur.execute("SELECT table_name FROM information_schema.tables WHERE table_schema=%s AND table_type='BASE TABLE' ORDER BY 1", (s,))
            names = [r[0] for r in cur.fetchall()]
            cur.execute("""
                SELECT kcu.table_name, kcu.column_name, ccu.table_name, ccu.column_name, tc.constraint_type
                FROM information_schema.table_constraints tc
                JOIN information_schema.key_column_usage kcu ON tc.constraint_name = kcu.constraint_name AND tc.table_schema = kcu.table_schema
                JOIN information_schema.constraint_column_usage ccu ON tc.constraint_name = ccu.constraint_name AND tc.table_schema = ccu.table_schema
                WHERE tc.table_schema = %s AND tc.constraint_type IN ('PRIMARY KEY','FOREIGN KEY')""", (s,))
            pks, fks = set(), {}
            for t, c, rt, rc, kind in cur.fetchall():
                if kind == "PRIMARY KEY":
                    pks.add((t, c))
                else:
                    fks.setdefault(t, []).append(ForeignKey(c, rt, rc))
            tables = {}
            for n in names:
                cur.execute("SELECT column_name, data_type FROM information_schema.columns WHERE table_schema=%s AND table_name=%s ORDER BY ordinal_position", (s, n))
                cols = [Column(c, t.upper(), (n, c) in pks) for c, t in cur.fetchall()]
                cur.execute(f'SELECT COUNT(*) FROM "{s}"."{n}"')
                rows = cur.fetchone()[0]
                for c in cols:
                    if "CHAR" in c.type or "TEXT" in c.type:
                        cur.execute(f'SELECT DISTINCT "{c.name}" FROM "{s}"."{n}" WHERE "{c.name}" IS NOT NULL LIMIT 21')
                        vals = [r[0] for r in cur.fetchall()]
                        c.samples = sorted(vals, key=str) if len(vals) <= 20 and all(len(str(v)) <= 40 for v in vals) else []
                tables[n] = Table(n, cols, fks.get(n, []), rows)
        finally:
            conn.rollback()
            conn.close()
        self._schema = Schema("postgres", tables)
        return self._schema

    def explain(self, sql: str) -> list[str]:
        conn = self._connect()
        try:
            cur = conn.cursor()
            cur.execute("EXPLAIN " + sql)
            return [r[0] for r in cur.fetchall()]
        except self._psycopg.Error as e:
            raise QueryError(_pg_msg(e)) from e
        finally:
            conn.rollback()
            conn.close()

    def execute(self, sql: str, timeout_s: float = 10.0) -> Result:
        conn = self._connect(timeout_s)
        t0 = time.perf_counter()
        try:
            cur = conn.cursor()
            cur.execute(sql)
            cols = [d.name for d in cur.description or []]
            rows = [[_jsonable(v) for v in r] for r in cur.fetchall()]
        except self._psycopg.Error as e:
            raise QueryError(_pg_msg(e)) from e
        finally:
            conn.rollback()
            conn.close()
        return Result(cols, rows, (time.perf_counter() - t0) * 1000)


def _pg_msg(e) -> str:
    return re.sub(r"\s+", " ", str(e).split("\nLINE")[0]).strip()


def _jsonable(v):
    import datetime
    import decimal
    if isinstance(v, decimal.Decimal):
        return float(v)
    if isinstance(v, (datetime.date, datetime.datetime)):
        return v.isoformat()
    return v


def open_source(url: str, name: str | None = None) -> DataSource:
    if url.startswith(("postgres://", "postgresql://")):
        return PostgresSource(url, name or "postgres")
    path = url.removeprefix("sqlite:///").removeprefix("sqlite://")
    return SQLiteSource(path, name)
