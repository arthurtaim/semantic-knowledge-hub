"""P4: missing-evidence detection (uncovered / insufficient) end-to-end, RU vs EN; exclusive scope 'в двух документах'.
Run: cd <worktree>/backend && PYTHONPATH=. ../.venv/bin/python <this file> <run dir of p3 (reuses its knowledge copy)>"""
import json, socket, sys
from datetime import date
from pathlib import Path
def _blocked(*a, **k): raise RuntimeError("network blocked")
socket.socket.connect = _blocked; socket.create_connection = _blocked
from fastapi.testclient import TestClient
from app.config import Settings
from app.main import create_app
from app.orchestration.claims import salient_terms

RUN = Path(sys.argv[1]).resolve(); KB = RUN / "knowledge"; R2 = RUN / "p4"; R2.mkdir(exist_ok=True)
FIX = Path.cwd().parent / "fixtures" / "knowledge"
s = Settings(_env_file=None, app_env="test", project_root=R2, local_knowledge_dir=KB, fixtures_dir=FIX, seed_fixtures=False,
             search_index_path=R2 / "search.sqlite3", app_state_path=R2 / "app.sqlite3", publication_state_path=R2 / "pub.sqlite3",
             work_state_path=R2 / "work.sqlite3", repository_refresh_seconds=0.0, ai_provider="mock", confluence_connector="disabled",
             m13_orchestration_enabled=True, entity_graph_enabled=True, m14_graph_evidence_enabled=True)
app = create_app(s); app.state.container.knowledge.today = lambda: date(2026, 11, 24)
H = {"X-SKH-Client": "test"}
c = TestClient(app, base_url="http://localhost", headers=H); c.__enter__()
for q in ["Какой срок хранения данных у SYN-FEEDY?",
          "Кто владелец SYN-FEEDY и какой у него срок хранения?",
          "What is the retention period of SYN-FEEDY?",
          "Какой RPO у SYN-FEEDY?"]:
    b = c.post("/api/assistant/ask", json={"question": q, "skill_id": "research_compare"}, headers=H).json()
    w = b.get("workflow") or {}
    nf = [l for l in b["answer"].split("\n") if "не найден" in l or "Не найдено" in l or "Сведений" in l]
    print(json.dumps({"q": q, "salient_terms": salient_terms(q), "state": w.get("state"), "confidence": b["confidence"],
                      "citations": [x["excerpt"][:60] for x in b["citations"]],
                      "claims": [(x.get("predicate"), x.get("value"), x.get("support")) for x in w.get("claims", [])],
                      "not_found_lines": nf}, ensure_ascii=False))
