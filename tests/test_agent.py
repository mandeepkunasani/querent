from querent import evals
from querent.agent import Agent, ExampleIndex, suggest_chart
from querent.llm import LLMError
from querent.repair import heuristic_fix
from querent.sample import GLOSSARY


def make(src, llm=None):
    return Agent(src, llm, GLOSSARY, evals.load("examples.json"))


def test_introspection(sqlite_src):
    s = sqlite_src.schema()
    assert {"orders", "order_items", "customers"} <= set(s.tables)
    assert any(fk.ref_table == "orders" for fk in s.tables["order_items"].fks)
    assert "UPI" in s.tables["payments"].col("method").samples


def test_offline_answers_with_trace_and_chart(sqlite_src):
    a = make(sqlite_src).ask("Revenue by month in 2026")
    assert a.ok and a.chart["type"] == "line"
    assert [t["step"] for t in a.trace] == ["introspect", "retrieve", "draft", "check", "dry run", "execute"]


def test_unanswerable_question_fails_cleanly(sqlite_src):
    a = make(sqlite_src).ask("what is the meaning of life")
    assert not a.ok and a.error


class Scripted:
    """A fake model: first a broken query, then whatever the repair step is told."""
    name = "scripted"

    def __init__(self):
        self.repairs = []

    def generate(self, q, ctx):
        return "SELECT nme FROM categories"

    def repair(self, q, sql, err, ctx):
        self.repairs.append(err)
        if len(self.repairs) > 1:
            raise LLMError("giving up")
        return "SELECT name FROM categories"


def test_self_correction_loop(sqlite_src):
    llm = Scripted()
    a = make(sqlite_src, llm).ask("list categories")
    assert a.ok and a.attempts == 2 and "nme" in llm.repairs[0]
    assert any(t["step"] == "repair" for t in a.trace)


def test_heuristic_fix(sqlite_src):
    s = sqlite_src.schema()
    assert heuristic_fix("SELECT nam FROM categories", "no such column: nam", s) == "SELECT name FROM categories"
    assert heuristic_fix("SELECT * FROM custmers", "no such table: custmers", s) == "SELECT * FROM customers"


def test_bm25_and_charts():
    idx = ExampleIndex([{"question": "orders per month", "sql": ""}, {"question": "top customers", "sql": ""}])
    assert idx.search("monthly orders per month")[0]["question"] == "orders per month"
    assert suggest_chart(["n"], [[3]])["type"] == "kpi"
    assert suggest_chart(["city", "n"], [["A", 1], ["B", 2]])["type"] == "bar"


def test_eval_accuracy_sqlite(sqlite_src):
    r = evals.run(make(sqlite_src))
    assert r["total"] == 30 and r["accuracy"] >= 90


def test_eval_accuracy_postgres(pg_src):
    r = evals.run(make(pg_src))
    assert r["accuracy"] >= 90
