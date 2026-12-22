"""Query history, kept in a small SQLite file next to the app."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path


class History:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()
        with self._db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS history (id INTEGER PRIMARY KEY, at REAL, source TEXT, question TEXT,
                          sql TEXT, ok INTEGER, row_count INTEGER, provider TEXT, ms REAL, starred INTEGER DEFAULT 0, trace TEXT)""")

    def _db(self):
        return sqlite3.connect(self.path)

    def add(self, source: str, ans) -> int:
        with self.lock, self._db() as db:
            cur = db.execute("INSERT INTO history (at, source, question, sql, ok, row_count, provider, ms, trace) VALUES (?,?,?,?,?,?,?,?,?)",
                             (time.time(), source, ans.question, ans.sql, int(ans.ok), len(ans.rows), ans.provider, ans.elapsed_ms, json.dumps(ans.trace)))
            return cur.lastrowid

    def list(self, limit: int = 50, starred: bool = False) -> list[dict]:
        with self._db() as db:
            db.row_factory = sqlite3.Row
            q = "SELECT id, at, source, question, sql, ok, row_count, provider, ms, starred FROM history"
            q += " WHERE starred = 1" if starred else ""
            return [dict(r) for r in db.execute(q + " ORDER BY id DESC LIMIT ?", (limit,))]

    def star(self, hid: int, on: bool) -> None:
        with self.lock, self._db() as db:
            db.execute("UPDATE history SET starred = ? WHERE id = ?", (int(on), hid))

    def clear(self) -> None:
        with self.lock, self._db() as db:
            db.execute("DELETE FROM history WHERE starred = 0")
