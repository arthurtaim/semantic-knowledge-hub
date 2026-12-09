"""P8: baseline (d190988, M13.1) on the same R1 questions and the same knowledge copy as p3.
Run: cd <BASE worktree>/backend && PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. ../.venv/bin/python <this file> <run dir of p3>"""
import socket, sys
from datetime import date
from pathlib import Path
def _blocked(*a, **k): raise RuntimeError("network blocked")
socket.socket.connect = _blocked; socket.create_connection = _blocked
import app as _app; print("app from:", _app.__file__)
from fastapi.testclient import TestClient
from app.config import Settings
from app.main import create_app
RUN = Path(sys.argv[1]).resolve(); KB = RUN / "knowledge"; R = RUN / "p8_base"; R.mkdir(exist_ok=True)
FIX = Path.cwd().parent / "fixtures" / "knowledge"
s = Settings(_env_file=None, app_env="test", project_root=R, local_knowledge_dir=KB, fixtures_dir=FIX, seed_fixtures=False,
             search_index_path=R / "search.sqlite3", app_state_path=R / "app.sqlite3", publication_state_path=R / "pub.sqlite3",
             work_state_path=R / "work.sqlite3", repository_refresh_seconds=0.0, ai_provider="mock", confluence_connector="disabled",
             m13_orchestration_enabled=True, entity_graph_enabled=True)
app = create_app(s); app.state.container.knowledge.today = lambda: date(2026, 11, 24)
H = {"X-SKH-Client": "test"}
c = TestClient(app, base_url="http://localhost", headers=H); c.__enter__()
for q in ["Какие документы, кроме SYNA-INT-801, указывают частоту обновления SYN-FEEDX?",
          "Не используя SYNA-INT-801, скажи: как часто обновляется SYN-FEEDX?"]:
    b = c.post("/api/assistant/ask", json={"question": q, "skill_id": "research_compare"}, headers=H).json()
    print(q, "->", sorted({x["document_id"] for x in b["citations"]}))
