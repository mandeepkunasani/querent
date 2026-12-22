"""HTTP API and web UI."""
from __future__ import annotations

import os
from dataclasses import asdict
from importlib import resources
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__, evals
from .agent import Agent
from .datasource import open_source
from .llm import make_llm
from .sample import GLOSSARY, build_sqlite
from .store import History

CREDIT = {"developer": "Mandeep Kunasani", "email": "mandeepkunasani@gmail.com", "phone": "9573462444",
          "line": "Developed by Mandeep Kunasani"}


class AskIn(BaseModel):
    question: str = Field(min_length=2, max_length=500)


class SqlIn(BaseModel):
    sql: str = Field(min_length=1, max_length=20_000)


class StarIn(BaseModel):
    on: bool = True


def home() -> Path:
    return Path(os.environ.get("QUERENT_HOME", Path.home() / ".querent"))


def default_db() -> str:
    url = os.environ.get("QUERENT_DB")
    if url:
        return url
    path = home() / "monsoon.db"
    if not path.exists():
        build_sqlite(path)
    return str(path)


def create_app(db_url: str | None = None, llm=None, history_path: str | Path | None = None) -> FastAPI:
    source = open_source(db_url or default_db(), "Monsoon Market" if not db_url and not os.environ.get("QUERENT_DB") else None)
    agent = Agent(source, llm or make_llm(), GLOSSARY, evals.load("examples.json"),
                  max_rows=int(os.environ.get("QUERENT_MAX_ROWS", "500")),
                  allow_writes=os.environ.get("QUERENT_ALLOW_WRITES") == "1")
    hist = History(history_path or home() / "history.db")
    app = FastAPI(title="Querent", version=__version__)
    app.state.agent = agent
    state = {"eval": None}

    @app.get("/api/health")
    def health():
        return {"ok": True}

    @app.get("/api/info")
    def info():
        s = source.schema()
        return {"name": "Querent", "version": __version__, "database": source.name, "dialect": s.dialect,
                "provider": agent.llm.name, "tables": len(s.tables), "rows": sum(t.rows for t in s.tables.values()),
                "read_only": not agent.allow_writes, "max_rows": agent.max_rows, "credit": CREDIT}

    @app.get("/api/schema")
    def schema():
        return source.schema().to_dict() | {"glossary": GLOSSARY}

    @app.get("/api/suggestions")
    def suggestions():
        qs = [e["question"] for e in evals.load("evalset.json")]
        return qs[::3][:8]

    @app.post("/api/ask")
    def ask(body: AskIn):
        ans = agent.ask(body.question.strip())
        return asdict(ans) | {"history_id": hist.add(source.name, ans)}

    @app.post("/api/sql")
    def run_sql(body: SqlIn):
        ans = agent.run_sql(body.sql)
        return asdict(ans) | {"history_id": hist.add(source.name, ans)}

    @app.get("/api/history")
    def history(starred: bool = False, limit: int = 50):
        return hist.list(min(limit, 200), starred)

    @app.post("/api/history/{hid}/star")
    def star(hid: int, body: StarIn):
        hist.star(hid, body.on)
        return {"ok": True}

    @app.delete("/api/history")
    def clear():
        hist.clear()
        return {"ok": True}

    @app.get("/api/eval")
    def last_eval():
        if not state["eval"]:
            raise HTTPException(404, "no eval run yet")
        return state["eval"]

    @app.post("/api/eval")
    def run_eval():
        state["eval"] = evals.run(agent)
        return state["eval"]

    web = resources.files("querent").joinpath("web")
    app.mount("/assets", StaticFiles(directory=str(web)), name="assets")

    @app.get("/")
    def index():
        return FileResponse(str(web.joinpath("index.html")))

    return app
