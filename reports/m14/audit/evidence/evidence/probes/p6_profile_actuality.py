"""P6: an analyst marks the profile's main source «Неактуален» (outdated) — does the profile change / mark it?
Also: the same outdated source in an ordinary answer gets the actuality warning (control).
Run: cd <worktree>/backend && PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. ../.venv/bin/python <this file> <run dir of p3>"""
import json, socket, sys
from datetime import date
from pathlib import Path
def _blocked(*a, **k): raise RuntimeError("network blocked")
socket.socket.connect = _blocked; socket.create_connection = _blocked
from fastapi.testclient import TestClient
from app.config import Settings
from app.main import create_app
RUN = Path(sys.argv[1]).resolve(); KB = RUN / "knowledge"; R = RUN / "p6"; R.mkdir(exist_ok=True)
FIX = Path.cwd().parent / "fixtures" / "knowledge"
s = Settings(_env_file=None, app_env="test", project_root=R, local_knowledge_dir=KB, fixtures_dir=FIX, seed_fixtures=False,
             search_index_path=R / "search.sqlite3", app_state_path=R / "app.sqlite3", publication_state_path=R / "pub.sqlite3",
             work_state_path=R / "work.sqlite3", repository_refresh_seconds=0.0, ai_provider="mock", confluence_connector="disabled",
             m13_orchestration_enabled=True, entity_graph_enabled=True, m14_graph_evidence_enabled=True, m14_semantic_profiles_enabled=True)
app = create_app(s); app.state.container.knowledge.today = lambda: date(2026, 11, 24)
H = {"X-SKH-Client": "test"}
c = TestClient(app, base_url="http://localhost", headers=H); c.__enter__()
pid = "derived:system:SYS-ARIS"
before = c.get(f"/api/semantic-profiles/{pid}", headers=H).json()
doc = c.get("/api/documents/DEMO-SRC-002", headers=H).json()
view = c.get("/api/documents/DEMO-SRC-002/actuality", headers=H).json()
r = c.put("/api/documents/DEMO-SRC-002/actuality", headers=H, json={"status": "outdated", "comment": "Синтетика: описание ARIS устарело, назначение изменилось.", "revision": doc["revision"], "expected_version": view.get("assessment", view).get("version", 0) if isinstance(view, dict) else 0})
print("PUT actuality:", r.status_code, r.text[:200])
after = c.get(f"/api/semantic-profiles/{pid}", headers=H).json()
print("profile artifact_revision before/after:", before["artifact_revision"], after["artifact_revision"], "state", after["state"])
print("purpose claim after:", [(x["aspect"], x["modality"], x["source"]["document_id"] if x.get("source") else None) for x in after["claims"] if x["aspect"] in ("purpose", "boundary")])
print("any 'actuality'/'outdated'/'Неактуален' in profile JSON:", any(t in json.dumps(after, ensure_ascii=False) for t in ("actuality", "outdated", "Неактуален")))
b = c.post("/api/assistant/ask", json={"question": "Какое назначение у ARIS?", "skill_id": "research_compare"}, headers=H).json()
w = b.get("workflow") or {}
print("answer warnings (control: citations carry actuality):", b.get("warnings"))
print("profiles in answer:", [(p["profile_id"], [(x["aspect"], x["modality"]) for x in p["claims"] if x["aspect"] == "purpose"]) for p in w.get("profiles", [])])
print("citations actuality:", [(x["document_id"], (x.get("actuality") or {}).get("status")) for x in b["citations"]])
