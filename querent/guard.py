"""Static safety checks that run before any SQL touches a database."""
from __future__ import annotations

from dataclasses import dataclass, field

from .sqltext import (IDENT, KEYWORD, NUMBER, PUNCT, QUOTED_IDENT, LexError, Token,
                      split_statements, strip_trailing_semicolons, tokenize, unquote)

WRITE_WORDS = {"insert", "update", "delete", "merge", "upsert", "replace", "truncate"}
DDL_WORDS = {"create", "alter", "drop", "rename", "grant", "revoke", "comment"}
NEVER_WORDS = {"attach", "detach", "pragma", "vacuum", "copy", "call", "do", "execute",
               "prepare", "load", "import", "lock", "listen", "notify", "begin", "commit",
               "rollback", "savepoint", "release", "set", "reindex", "analyze"}
BANNED_FUNCS = {"pg_sleep", "pg_read_file", "pg_read_binary_file", "pg_ls_dir", "lo_import",
                "lo_export", "dblink", "dblink_exec", "pg_terminate_backend", "pg_cancel_backend",
                "load_extension", "readfile", "writefile", "edit", "randomblob", "zeroblob",
                "set_config", "pg_reload_conf", "query_to_xml"}


@dataclass
class GuardResult:
    ok: bool
    sql: str
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    tables: set[str] = field(default_factory=set)
    limited: bool = False


def referenced_tables(tokens: list[Token]) -> tuple[set[str], set[str]]:
    """Tables after FROM/JOIN, and names defined by WITH (CTEs)."""
    tables, ctes = set(), set()
    for i, t in enumerate(tokens):
        if t.is_kw("from", "join") and i + 1 < len(tokens):
            nxt = tokens[i + 1]
            if nxt.kind in (IDENT, QUOTED_IDENT):
                name = unquote(nxt)
                if i + 3 < len(tokens) and tokens[i + 2].text == "." and tokens[i + 3].kind in (IDENT, QUOTED_IDENT):
                    name = unquote(tokens[i + 3])
                tables.add(name.lower())
            # FROM a, b
            j = i + 2
            while j + 1 < len(tokens) and t.is_kw("from"):
                if tokens[j].text == "," and tokens[j + 1].kind in (IDENT, QUOTED_IDENT):
                    tables.add(unquote(tokens[j + 1]).lower())
                    j += 2
                    continue
                if tokens[j].kind in (KEYWORD,) and tokens[j].lower not in ("as",):
                    break
                j += 1
        if t.kind in (IDENT, QUOTED_IDENT) and i + 1 < len(tokens) and tokens[i + 1].is_kw("as") \
                and i + 2 < len(tokens) and tokens[i + 2].text == "(":
            if i == 1 or tokens[i - 1].is_kw("with", "recursive") or tokens[i - 1].text == ",":
                ctes.add(unquote(t).lower())
    return tables - ctes, ctes


def check(sql: str, known_tables: set[str] | None = None, *, allow_writes: bool = False,
          max_rows: int = 500) -> GuardResult:
    sql = strip_trailing_semicolons(sql or "")
    res = GuardResult(ok=False, sql=sql)
    if not sql:
        res.errors.append("empty query")
        return res
    try:
        stmts = split_statements(sql)
        tokens = tokenize(sql)
    except LexError as e:
        res.errors.append(f"could not read the SQL: {e}")
        return res
    if len(stmts) != 1:
        res.errors.append("only one statement is allowed")
        return res
    words = {t.lower for t in tokens if t.kind == KEYWORD}
    first = next((t for t in tokens if t.text != "("), None)
    if first is None or not first.is_kw("select", "with", "values"):
        if not (allow_writes and first is not None and first.lower in WRITE_WORDS):
            res.errors.append("only SELECT queries are allowed in read-only mode")
    if words & NEVER_WORDS:
        res.errors.append("blocked keyword: " + ", ".join(sorted(words & NEVER_WORDS)))
    if words & DDL_WORDS:
        res.errors.append("schema changes are not allowed: " + ", ".join(sorted(words & DDL_WORDS)))
    writes = words & WRITE_WORDS
    if writes and not allow_writes:
        res.errors.append("data changes are not allowed: " + ", ".join(sorted(writes)))
    for i, t in enumerate(tokens):
        if t.kind == IDENT and t.lower in BANNED_FUNCS and i + 1 < len(tokens) and tokens[i + 1].text == "(":
            res.errors.append(f"function {t.text}() is not allowed")
        if t.kind == IDENT and t.lower.startswith(("pg_catalog", "information_schema", "sqlite_")):
            res.warnings.append(f"reads system catalog {t.text}")
    tables, _ = referenced_tables(tokens)
    res.tables = tables
    if known_tables is not None:
        unknown = sorted(x for x in tables if x not in known_tables and not x.startswith(("sqlite_", "pg_", "information_schema")))
        if unknown:
            res.errors.append("unknown table: " + ", ".join(unknown))
    if res.errors:
        return res
    res.ok = True
    if not writes:
        res.sql, res.limited = enforce_limit(sql, tokens, max_rows)
    return res


def enforce_limit(sql: str, tokens: list[Token], max_rows: int) -> tuple[str, bool]:
    """Add or tighten the outermost LIMIT."""
    depth = 0
    limit_tok = None
    for i, t in enumerate(tokens):
        if t.text == "(":
            depth += 1
        elif t.text == ")":
            depth -= 1
        elif depth == 0 and t.is_kw("limit"):
            limit_tok = i
    if limit_tok is not None and limit_tok + 1 < len(tokens):
        num = tokens[limit_tok + 1]
        if num.kind == NUMBER and num.text.isdigit():
            if int(num.text) <= max_rows:
                return sql, False
            return sql[: num.pos] + str(max_rows) + sql[num.pos + len(num.text):], True
        return f"SELECT * FROM ({sql}) AS q LIMIT {max_rows}", True
    if tokens and tokens[-1].kind == PUNCT and tokens[-1].text == ")" and tokens[0].text == "(":
        return f"SELECT * FROM {sql} AS q LIMIT {max_rows}", True
    return f"{sql}\nLIMIT {max_rows}", True
