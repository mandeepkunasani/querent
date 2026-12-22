"""A small SQL lexer.

Querent never trusts SQL text it did not check. The guard, the repair step and
the LIMIT rewriter all work on the tokens produced here, so comments and string
literals can never smuggle a keyword past them.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterator

KEYWORD, IDENT, QUOTED_IDENT, STRING, NUMBER, OP, PUNCT, PARAM = (
    "keyword", "ident", "quoted_ident", "string", "number", "op", "punct", "param",
)

# Words we treat as keywords. Anything else that looks like a word is an identifier.
KEYWORDS = {
    "select", "from", "where", "group", "by", "order", "having", "limit", "offset",
    "join", "inner", "left", "right", "full", "outer", "cross", "on", "using", "as",
    "and", "or", "not", "in", "is", "null", "like", "ilike", "between", "case", "when",
    "then", "else", "end", "distinct", "all", "union", "intersect", "except", "with",
    "recursive", "asc", "desc", "nulls", "first", "last", "exists", "any", "some",
    "insert", "update", "delete", "merge", "upsert", "replace", "into", "values", "set",
    "create", "alter", "drop", "truncate", "rename", "grant", "revoke", "comment",
    "attach", "detach", "pragma", "vacuum", "analyze", "reindex", "copy", "call", "do",
    "execute", "prepare", "deallocate", "begin", "commit", "rollback", "savepoint",
    "release", "lock", "listen", "notify", "unlisten", "load", "import", "explain",
    "over", "partition", "window", "filter", "true", "false", "cast", "interval",
    "fetch", "next", "rows", "row", "only", "returning", "conflict", "nothing",
    "table", "index", "view", "database", "schema", "temp", "temporary", "trigger",
}


@dataclass(frozen=True)
class Token:
    kind: str
    text: str
    pos: int

    @property
    def lower(self) -> str:
        return self.text.lower()

    def is_kw(self, *words: str) -> bool:
        return self.kind == KEYWORD and self.lower in words


class LexError(ValueError):
    pass


def tokenize(sql: str) -> list[Token]:
    return list(_iter_tokens(sql))


def _iter_tokens(sql: str) -> Iterator[Token]:
    i, n = 0, len(sql)
    while i < n:
        c = sql[i]
        if c.isspace():
            i += 1
            continue
        # comments
        if sql.startswith("--", i):
            j = sql.find("\n", i)
            i = n if j < 0 else j + 1
            continue
        if sql.startswith("/*", i):
            j = sql.find("*/", i + 2)
            if j < 0:
                raise LexError("unterminated block comment")
            i = j + 2
            continue
        # strings (standard SQL doubles the quote to escape it)
        if c == "'" or (c in "eE" and i + 1 < n and sql[i + 1] == "'"):
            start = i
            if c != "'":
                i += 1
            i += 1
            while True:
                if i >= n:
                    raise LexError("unterminated string literal")
                if sql[i] == "\\" and c in "eE":
                    i += 2
                    continue
                if sql[i] == "'":
                    if i + 1 < n and sql[i + 1] == "'":
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            yield Token(STRING, sql[start:i], start)
            continue
        # postgres dollar quoting: $tag$ ... $tag$
        if c == "$" and i + 1 < n and (sql[i + 1] == "$" or sql[i + 1].isalpha() or sql[i + 1] == "_"):
            j = sql.find("$", i + 1)
            tag = sql[i : j + 1] if j > 0 else ""
            if tag and all(ch.isalnum() or ch == "_" for ch in tag[1:-1]):
                end = sql.find(tag, j + 1)
                if end < 0:
                    raise LexError("unterminated dollar-quoted string")
                yield Token(STRING, sql[i : end + len(tag)], i)
                i = end + len(tag)
                continue
        if c == "$" and i + 1 < n and sql[i + 1].isdigit():
            j = i + 1
            while j < n and sql[j].isdigit():
                j += 1
            yield Token(PARAM, sql[i:j], i)
            i = j
            continue
        if c in "\"`[":
            close = {"\"": "\"", "`": "`", "[": "]"}[c]
            j = i + 1
            while True:
                if j >= n:
                    raise LexError("unterminated quoted identifier")
                if sql[j] == close:
                    if close != "]" and j + 1 < n and sql[j + 1] == close:
                        j += 2
                        continue
                    break
                j += 1
            yield Token(QUOTED_IDENT, sql[i : j + 1], i)
            i = j + 1
            continue
        if c.isdigit() or (c == "." and i + 1 < n and sql[i + 1].isdigit()):
            j = i
            while j < n and (sql[j].isdigit() or sql[j] in ".eE" or (sql[j] in "+-" and sql[j - 1] in "eE")):
                j += 1
            yield Token(NUMBER, sql[i:j], i)
            i = j
            continue
        if c.isalpha() or c == "_":
            j = i
            while j < n and (sql[j].isalnum() or sql[j] in "_$"):
                j += 1
            word = sql[i:j]
            yield Token(KEYWORD if word.lower() in KEYWORDS else IDENT, word, i)
            i = j
            continue
        if c in "?:" and (c == "?" or (i + 1 < n and (sql[i + 1].isalpha()))):
            if c == ":" and i + 1 < n and sql[i + 1] == ":":
                yield Token(OP, "::", i)
                i += 2
                continue
            j = i + 1
            while j < n and (sql[j].isalnum() or sql[j] == "_"):
                j += 1
            yield Token(PARAM, sql[i:j], i)
            i = j
            continue
        for op in ("<>", "!=", ">=", "<=", "||", "::", "->>", "->", "#>>", "#>"):
            if sql.startswith(op, i):
                yield Token(OP, op, i)
                i += len(op)
                break
        else:
            if c in "(),;.":
                yield Token(PUNCT, c, i)
            else:
                yield Token(OP, c, i)
            i += 1


def unquote(token: Token) -> str:
    if token.kind == QUOTED_IDENT:
        inner = token.text[1:-1]
        q = token.text[0]
        return inner.replace(q * 2, q) if q != "[" else inner
    return token.text


def split_statements(sql: str) -> list[str]:
    """Split on top-level semicolons, ignoring ones inside strings or comments."""
    toks = tokenize(sql)
    parts: list[str] = []
    start = 0
    for t in toks:
        if t.kind == PUNCT and t.text == ";":
            chunk = sql[start : t.pos].strip()
            if chunk:
                parts.append(chunk)
            start = t.pos + 1
    tail = sql[start:].strip()
    if tail and any(tt.pos >= start for tt in toks):
        parts.append(tail)
    return parts


def strip_trailing_semicolons(sql: str) -> str:
    s = sql.strip()
    while s.endswith(";"):
        s = s[:-1].rstrip()
    return s
