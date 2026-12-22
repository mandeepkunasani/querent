from fastapi.testclient import TestClient
from querent.llm import OfflineLLM
from querent.server import create_app


def test_api_round_trip(sqlite_src, tmp_path):
    c = TestClient(create_app(str(sqlite_src.path), OfflineLLM(), tmp_path / "h.db"))
    info = c.get("/api/info").json()
    assert info["credit"]["line"] == "Developed by Mandeep Kunasani" and info["read_only"]
    a = c.post("/api/ask", json={"question": "How many customers are there?"}).json()
    assert a["ok"] and a["rows"] == [[700]]
    bad = c.post("/api/sql", json={"sql": "DELETE FROM orders"}).json()
    assert not bad["ok"]
    hist = c.get("/api/history").json()
    assert len(hist) == 2
    c.post(f"/api/history/{hist[0]['id']}/star", json={"on": True})
    assert len(c.get("/api/history?starred=true").json()) == 1
    page = c.get("/")
    assert page.status_code == 200 and "Developed by Mandeep Kunasani" in page.text
    assert c.get("/assets/app.css").status_code == 200
