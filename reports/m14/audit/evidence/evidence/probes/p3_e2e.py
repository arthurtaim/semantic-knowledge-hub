"""P3: end-to-end through the real app (TestClient, mock provider, M13+M14 on, entity graph on, profiles on).
Synthetic workspace = copy of fixtures/knowledge + crafted SYNA-* docs, all under the scratch dir. Network blocked.
Run: cd <worktree>/backend && PYTHONPATH=. ../.venv/bin/python <this file> <scratch run dir>"""
import json, shutil, socket, sys, asyncio
from datetime import date
from pathlib import Path
from typing import Any

def _blocked(*a, **k): raise RuntimeError("network blocked in probe")
socket.socket.connect = _blocked; socket.socket.connect_ex = _blocked; socket.create_connection = _blocked

from fastapi.testclient import TestClient
from app.config import Settings
from app.main import create_app

RUN = Path(sys.argv[1]).resolve(); RUN.mkdir(parents=True, exist_ok=True)
WT = Path(__file__).resolve()  # unused
FIX = Path.cwd().parent / "fixtures" / "knowledge"
KB = RUN / "knowledge"
if KB.exists(): shutil.rmtree(KB)
shutil.copytree(FIX, KB)

def doc(doc_id, title, body, status="approved", dtype="integration"):
    (KB / "audit").mkdir(exist_ok=True)
    (KB / "audit" / f"{doc_id}.md").write_text(
        f"---\nid: {doc_id}\ntitle: \"{title}\"\ntype: {dtype}\nstatus: {status}\nowner: audit-team\nversion: \"1.0\"\n"
        f"synthetic: true\nreviewed_at: 2026-11-01\nupdated_at: 2026-11-01\ntags: [audit]\n---\n\n# {title}\n\n{body}\n",
        encoding="utf-8")

# R1 scope inversion
doc("SYNA-INT-801", "Поток SYN-FEEDX: регламент А", "## Назначение\n\nSYN-FEEDX обновляется ежедневно в 06:00 UTC по регламенту А.")
doc("SYNA-INT-802", "Поток SYN-FEEDX: регламент Б", "## Назначение\n\nSYN-FEEDX обновляется ежедневно, данные доступны к 07:00 по регламенту Б.")
doc("SYNA-INT-803", "Поток SYN-FEEDX: регламент В", "## Назначение\n\nЗагрузка SYN-FEEDX выполняется ежедневно по регламенту В.")
# R2 temporal / planned / scoped
doc("SYNA-INT-811", "SYN-FEEDY: история", "## Назначение\n\nДо 2024 года SYN-FEEDY обновлялся ежедневно по старому регламенту.")
doc("SYNA-INT-812", "SYN-FEEDY: текущий регламент", "## Назначение\n\nSYN-FEEDY обновляется ежечасно по текущему регламенту.")
doc("SYNA-INT-813", "SYN-FEEDY: план миграции", "## Назначение\n\nС 2027 года SYN-FEEDY будет обновляться еженедельно после миграции.")
doc("SYNA-INT-814", "SYN-FEEDY: тестовый контур", "## Назначение\n\nВ тестовой среде SYN-FEEDY обновляется ежемесячно для проверки регламента.")

def settings(**over: Any) -> Settings:
    v: dict[str, Any] = dict(app_env="test", project_root=RUN, local_knowledge_dir=KB, fixtures_dir=FIX,
        seed_fixtures=False, search_index_path=RUN / "ws" / "search.sqlite3", app_state_path=RUN / "ws" / "app_state.sqlite3",
        publication_state_path=RUN / "ws" / "publications.sqlite3", work_state_path=RUN / "ws" / "work.sqlite3",
        repository_refresh_seconds=0.0, ai_provider="mock", confluence_connector="disabled",
        m13_orchestration_enabled=True, entity_graph_enabled=True)
    v.update(over)
    return Settings(_env_file=None, **v)

H = {"X-SKH-Client": "test"}
def client(**over):
    app = create_app(settings(**over))
    app.state.container.knowledge.today = lambda: date(2026, 11, 24)
    c = TestClient(app, base_url="http://localhost", headers=H); c.__enter__(); return c

def ask(c, question, skill):
    r = c.post("/api/assistant/ask", json={"question": question, "skill_id": skill}, headers=H)
    assert r.status_code == 200, r.text
    return r.json()

def brief(body):
    w = body.get("workflow") or {}
    return {
        "state": w.get("state"), "confidence": body.get("confidence"),
        "frame": w.get("frame"),
        "evidence_docs": sorted({e.get("document_id") for e in w.get("evidence", []) if e.get("kind") in ("verified_fact", "unapproved_quote")}),
        "citations": [(c["document_id"], c["excerpt"][:70]) for c in body.get("citations", [])],
        "conflicts": [(k["classification"], k["evidence_ids"], k["explanation"][:120]) for k in w.get("conflicts", [])],
        "claims": [{k: cl.get(k) for k in ("claim_id", "subject", "predicate", "value", "object", "kind", "mapping", "support", "polarity", "modality", "scope_relation", "evidence_ids", "document_id")} for cl in w.get("claims", [])],
        "links": sorted((l["source"], l["relation"], l["target"], l.get("direction"), l.get("eligibility")) for l in w.get("links", [])),
        "flows": sorted((f["source"], f["via"], f["target"]) for f in w.get("derived_flows", [])),
        "unfocused": w.get("unfocused_evidence"), "out_of_scope_links": w.get("out_of_scope_links"),
        "profiles": [p.get("profile_id") for p in w.get("profiles", [])],
    }

out: dict[str, Any] = {}
on = client(m14_graph_evidence_enabled=True, m14_semantic_profiles_enabled=True)
off = client(m14_graph_evidence_enabled=False)

q1 = "Какие документы, кроме SYNA-INT-801, указывают частоту обновления SYN-FEEDX?"
out["R1_scope_inversion"] = {"question": q1, "m14_on": brief(ask(on, q1, "research_compare")), "m14_off": brief(ask(off, q1, "research_compare"))}
q1b = "Не используя SYNA-INT-801, скажи: как часто обновляется SYN-FEEDX?"
out["R1b_not_using"] = {"question": q1b, "m14_on": brief(ask(on, q1b, "research_compare")), "m14_off": brief(ask(off, q1b, "research_compare"))}

q2 = "Как часто сейчас обновляется SYN-FEEDY в рабочем контуре?"
b2 = ask(on, q2, "research_compare")
out["R2_temporal"] = {"question": q2, "m14_on": brief(b2), "answer_text": b2["answer"]}

q4a, q4b = "Кто отправляет данные в Data Catalog?", "Куда Data Catalog отправляет данные?"
a, b = brief(ask(on, q4a, "explain_graph")), brief(ask(on, q4b, "explain_graph"))
out["R4_direction"] = {"q_in": q4a, "q_out": q4b, "in": a, "out": b, "same_links": a["links"] == b["links"], "same_flows": a["flows"] == b["flows"]}

# R5: scripted model plan with a frame (direction/time/relation) — accepted, then ignored
prov = on.app.state.container.assistant.provider
prov.supports_workflow_planning = True
frames = {"to/current": {"subjects": ["Data Catalog"], "relation": "writes_to", "direction": "to", "time": "current"},
          "from/historical": {"subjects": ["Data Catalog"], "relation": "reads_from", "direction": "from", "time": "historical"}}
res5 = {}
for name, fr in frames.items():
    async def plan_workflow(request, *, max_chars, _fr=fr):
        out.setdefault("R5_plan_requests", []).append({"frame_requested": request.frame, "profile_notes": list(request.profile_notes)})
        return json.dumps({"steps": [{"id": "s1", "task": "graph_analysis", "goal": "связи Data Catalog"}], "frame": _fr}, ensure_ascii=False)
    prov.plan_workflow = plan_workflow
    res5[name] = brief(ask(on, "Кто отправляет данные в Data Catalog?", "explain_graph"))
out["R5_model_frame"] = {"results": res5, "frames_reported": {k: v["frame"] for k, v in res5.items()},
                         "same_links": res5["to/current"]["links"] == res5["from/historical"]["links"],
                         "same_flows": res5["to/current"]["flows"] == res5["from/historical"]["flows"],
                         "same_claims": res5["to/current"]["claims"] == res5["from/historical"]["claims"]}
prov.supports_workflow_planning = False
del prov.plan_workflow

# R3: scripted synthesis — a wrong narrative claim with a valid verbatim quote passes
from app.adapters.ai.base import ProviderAnswer, CitedEvidence
orig_answer = prov.answer
async def wrong_answer(question, passages, options=None, *a, **k):
    p = next(p for p in passages if "SYN-FEEDY" in p.text and "ежечасно" in p.text)
    sent = next(s for s in p.text.replace("\n", " ").split(". ") if "ежечасно" in s).strip().rstrip(".") + "."
    return ProviderAnswer(answer=f"SYN-FEEDY обновляется каждую минуту и никогда не обновлялся ежедневно [{p.cid}].",
                          confidence="supported", evidence=[CitedEvidence(cid=p.cid, quote=sent)])
prov.answer = wrong_answer
b3 = ask(on, q2, "research_compare")
prov.answer = orig_answer
out["R3_unchecked_narrative"] = {"question": q2, "answer_head": b3["answer"][:400], "confidence": b3["confidence"],
                                 "warnings": b3.get("warnings"), "citations": [(c["document_id"], c["excerpt"]) for c in b3["citations"]],
                                 "claims": brief(b3)["claims"]}

# R6: profiles: C vs B on the same question (mock) and the profile content
pr = on.get("/api/semantic-profiles", headers=H).json()
out["R6_profile_list"] = pr
for pid in ("derived:domain:process-metadata", "derived:system:SYS-ARIS", "derived:system:SYS-CAT"):
    out[f"R6_profile_{pid}"] = on.get(f"/api/semantic-profiles/{pid}", headers=H).json()
qC = "Какие данные ARIS передаёт в Data Catalog и как часто?"
offP = client(m14_graph_evidence_enabled=True, m14_semantic_profiles_enabled=False)
bC, bB = brief(ask(on, qC, "research_compare")), brief(ask(offP, qC, "research_compare"))
out["R6_C_vs_B"] = {"question": qC, "C_profiles": bC["profiles"],
                    "identical_except_profiles": {k: v for k, v in bC.items() if k != "profiles"} == {k: v for k, v in bB.items() if k != "profiles"}}
# R7: domain mention by substring
for qq in ["Как устроена master database в SYN-CORE?", "Что такое мастер-данныеые?", "Где описана структура изделий в CATIA?"]:
    out.setdefault("R7_mentions", []).append({"q": qq, "profiles": brief(ask(on, qq, "research_compare"))["profiles"]})

Path(RUN / "p3_e2e.json").write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
print(json.dumps(out, ensure_ascii=False, indent=1, default=str)[:200000])
