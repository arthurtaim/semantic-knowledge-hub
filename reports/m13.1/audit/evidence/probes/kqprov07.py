"""Audit probe: KQ-PROV-07 answer warnings + citation statuses (read-only, temp state)."""
import json
from pathlib import Path
from app.evaluation.knowledge_eval import eval_client
kb = Path("../fixtures/knowledge")
for inc in (True, False):
    with eval_client(kb) as c:
        r = c.post("/api/assistant/ask", json={"question": "Как устроена ночная полная выгрузка ARIS?", "include_drafts": False, "include_deprecated": inc, "sources": ["team"]})
        a = r.json()
        print("include_deprecated", inc, r.status_code, a["confidence"])
        print("  warnings:", a["warnings"])
        print("  citations:", [(x["document_id"], x.get("status")) for x in a["citations"]])
        print("  excluded:", [(x["document_id"], x.get("status")) for x in a.get("excluded_sources") or []])
        tail = a["answer"][-200:]
        print("  answer tail:", tail.replace("\n"," "))
