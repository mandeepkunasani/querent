"""Command line: querent serve | ask | sql | eval | sample"""
from __future__ import annotations

import argparse
import json
import sys

from . import evals
from .agent import Agent
from .datasource import open_source
from .llm import make_llm
from .sample import GLOSSARY, build_postgres, build_sqlite


def _agent(args) -> Agent:
    from .server import default_db
    return Agent(open_source(args.db or default_db()), make_llm(args.llm), GLOSSARY, evals.load("examples.json"))


def _table(cols, rows, limit=20):
    if not cols:
        return ""
    data = [[str(c) for c in cols]] + [[("" if v is None else str(v)) for v in r] for r in rows[:limit]]
    w = [max(len(r[i]) for r in data) for i in range(len(cols))]
    lines = [" | ".join(c.ljust(w[i]) for i, c in enumerate(r)) for r in data]
    lines.insert(1, "-+-".join("-" * x for x in w))
    if len(rows) > limit:
        lines.append(f"... {len(rows) - limit} more rows")
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="querent", description="Ask your database in plain English. Developed by Mandeep Kunasani.")
    ap.add_argument("--db", help="sqlite path or postgresql:// URL (default: built-in Monsoon Market sample)")
    ap.add_argument("--llm", choices=["offline", "claude"], help="model provider (default: claude if ANTHROPIC_API_KEY is set)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve"); s.add_argument("--host", default="127.0.0.1"); s.add_argument("--port", type=int, default=8040)
    a = sub.add_parser("ask"); a.add_argument("question"); a.add_argument("--json", action="store_true")
    q = sub.add_parser("sql"); q.add_argument("sql")
    e = sub.add_parser("eval"); e.add_argument("--min", type=float, default=0, help="exit 1 below this accuracy")
    m = sub.add_parser("sample"); m.add_argument("target", help="sqlite path or postgresql:// URL")
    args = ap.parse_args(argv)

    if args.cmd == "serve":
        import uvicorn
        from .server import create_app
        uvicorn.run(create_app(args.db), host=args.host, port=args.port)
        return 0
    if args.cmd == "sample":
        (build_postgres if args.target.startswith("postgres") else build_sqlite)(args.target)
        print(f"Monsoon Market sample loaded into {args.target}")
        return 0
    agent = _agent(args)
    if args.cmd == "eval":
        r = evals.run(agent)
        for x in r["results"]:
            print(f"{'PASS' if x['pass'] else 'FAIL'}  #{x['id']:>2}  {x['question']}")
        print(f"\nExecution accuracy: {r['accuracy']}% ({r['passed']}/{r['total']}) on {r['dialect']} with {r['provider']}, {r['seconds']}s")
        return 0 if r["accuracy"] >= args.min else 1
    ans = agent.ask(args.question) if args.cmd == "ask" else agent.run_sql(args.sql)
    if getattr(args, "json", False):
        from dataclasses import asdict
        print(json.dumps(asdict(ans), default=str, indent=2))
        return 0 if ans.ok else 1
    for t in ans.trace:
        print(f"  {'✓' if t['status'] == 'ok' else '✗'} {t['step']:<10} {t['detail']}")
    print("\n" + ans.sql + "\n")
    if ans.ok:
        print(_table(ans.columns, ans.rows))
        return 0
    print(f"Could not answer: {ans.error}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
