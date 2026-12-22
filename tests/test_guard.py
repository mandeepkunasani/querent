import pytest
from querent import guard
from querent.sqltext import split_statements, tokenize

T = {"orders", "customers"}


def test_plain_select_gets_limit():
    r = guard.check("SELECT * FROM orders", T, max_rows=100)
    assert r.ok and r.limited and r.sql.rstrip().endswith("LIMIT 100")


def test_existing_small_limit_kept_large_one_tightened():
    assert guard.check("SELECT * FROM orders LIMIT 5", T).sql.endswith("LIMIT 5")
    assert guard.check("SELECT * FROM orders LIMIT 99999", T, max_rows=50).sql.endswith("LIMIT 50")


@pytest.mark.parametrize("sql", [
    "DROP TABLE orders", "DELETE FROM orders", "UPDATE orders SET status='x'",
    "SELECT 1; DROP TABLE orders", "ATTACH DATABASE 'x' AS y", "PRAGMA writable_schema=1",
    "SELECT pg_sleep(10)", "WITH x AS (DELETE FROM orders RETURNING *) SELECT * FROM x",
    "SELECT * FROM secrets",
])
def test_blocked(sql):
    assert not guard.check(sql, T).ok


def test_keywords_inside_strings_and_comments_are_ignored():
    r = guard.check("SELECT 'drop table; delete' AS note FROM orders -- update everything", T)
    assert r.ok, r.errors


def test_cte_names_are_not_unknown_tables():
    assert guard.check("WITH big AS (SELECT * FROM orders) SELECT * FROM big", T).ok


def test_writes_only_when_allowed():
    assert guard.check("DELETE FROM orders WHERE id = 1", T, allow_writes=True).ok


def test_lexer_splits_on_top_level_semicolons_only():
    assert len(split_statements("SELECT ';' FROM orders; SELECT 2")) == 2
    assert [t.kind for t in tokenize("$$a;b$$")] == ["string"]
