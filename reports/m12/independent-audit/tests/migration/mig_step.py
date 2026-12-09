"""A-G3-13 / A-CROSS-09 — G3 app_state migration on a disposable OLD database (own driver, synthetic data).

Run with the python of the tree under test and PYTHONPATH=<tree>/backend:
    mig_step.py <step> <state_dir> <knowledge_dir> <out_json>
Steps: seed_old (main ad390be) · upgrade (tip) · restart (tip) · rollback (main) · reupgrade (tip) · flag_off (tip).
Each step builds the app in-process (TestClient, no ports), with outbound sockets blocked."""

from __future__ import annotations

import json
import socket
import sqlite3
import sys
from datetime import date
from pathlib import Path


def _block(*_a: object, **_k: object) -> None:
    raise RuntimeError("outbound network blocked in migration driver")


socket.socket.connect = _block  # type: ignore[method-assign]
socket.socket.connect_ex = _block  # type: ignore[method-assign]
socket.create_connection = _block  # type: ignore[assignment]

from fastapi.testclient import TestClient  # noqa: E402

import app  # noqa: E402
from app.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402

STEP, STATE, KNOW, OUT = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4])
H = {"X-SKH-Client": "test"}


def settings(**over: object) -> Settings:
    values: dict[str, object] = {
        "app_env": "test",
        "project_root": STATE,
        "local_knowledge_dir": KNOW,
        "fixtures_dir": KNOW,
        "seed_fixtures": False,
        "search_index_path": STATE / "search.sqlite3",
        "app_state_path": STATE / "app_state.sqlite3",
        "publication_state_path": STATE / "publications.sqlite3",
        "work_state_path": STATE / "work.sqlite3",
        "repository_refresh_seconds": 0.0,
        "ai_provider": "mock",
        "confluence_connector": "disabled",
    }
    values.update(over)
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


def schema(path: Path) -> dict[str, str]:
    con = sqlite3.connect(path)
    try:
        return {n: s for n, s in con.execute("SELECT name, sql FROM sqlite_master WHERE sql IS NOT NULL ORDER BY name")}
    finally:
        con.close()


def rows(path: Path) -> dict[str, list[list[object]]]:
    con = sqlite3.connect(path)
    try:
        out: dict[str, list[list[object]]] = {}
        for (name,) in con.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"):
            out[name] = [list(r) for r in con.execute(f'SELECT * FROM "{name}" ORDER BY 1')]
        return out
    finally:
        con.close()


res: dict[str, object] = {"step": STEP, "app_file": app.__file__}
over: dict[str, object] = {"quality_review_enabled": False} if STEP == "flag_off" else {}
appl = create_app(settings(**over))
appl.state.container.knowledge.today = lambda: date(2026, 11, 24)
with TestClient(appl, base_url="http://localhost", headers=H) as c:
    res["health"] = c.get("/api/health").status_code
    doc = c.get("/api/documents/AUD-MIG-1").json()
    res["doc_revision"] = doc.get("revision")
    drafts = c.get("/api/drafts").json()
    res["drafts"] = sorted(
        (d.get("id"), d.get("document_id"), d.get("status") or d.get("state"))
        for d in (drafts.get("items", drafts) if isinstance(drafts, dict) else drafts)
    )
    if STEP == "seed_old":
        r = c.post(
            "/api/drafts",
            json={
                "document_id": "AUD-MIG-1",
                "base_revision": doc["revision"],
                "proposed_content": doc["raw"].rstrip("\n") + "\n\nДобавленный абзац синтетического предложения.\n",
                "reason": "Синтетическое предложение для проверки миграции",
            },
        )
        res["seed_draft"] = r.status_code
        p = c.post("/api/projects", json={"title": "AUD миграция", "key": "AUDM"})
        res["seed_project"] = p.status_code
    if STEP in ("upgrade", "restart", "reupgrade", "flag_off"):
        st = c.get("/api/documents/AUD-MIG-1/quality-review")
        res["qr_state_status"] = st.status_code
        if st.status_code == 200:
            latest = st.json().get("latest") or st.json().get("review")
            res["qr_latest_id"] = latest.get("review_id") if isinstance(latest, dict) else None
        if STEP == "upgrade":
            run = c.post("/api/documents/AUD-MIG-1/quality-review", json={"base_revision": doc["revision"]})
            res["qr_run_status"] = run.status_code
            body = run.json()
            res["qr_run_id"] = body.get("review_id")
            res["qr_findings"] = [(f["id"], f["code"]) for f in body.get("findings", [])]
            if body.get("findings"):
                fid = body["findings"][0]["id"]
                d = c.post(f"/api/quality-reviews/{body['review_id']}/findings/{fid}/decision", json={"decision": "rejected"})
                res["qr_decision_status"] = d.status_code
                if d.status_code != 200:
                    res["qr_decision_body"] = d.text[:300]
        if STEP == "flag_off":
            r = c.post("/api/documents/AUD-MIG-1/quality-review", json={"base_revision": doc["revision"]})
            res["qr_run_status_off"] = r.status_code
            res["qr_run_body_off"] = r.json()
    res["session_quality"] = c.get("/api/session").json().get("features", {}).get("quality_review")

res["schema_app_state"] = schema(STATE / "app_state.sqlite3")
res["rows_app_state"] = rows(STATE / "app_state.sqlite3")
if (STATE / "work.sqlite3").exists():
    res["schema_work"] = schema(STATE / "work.sqlite3")
OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
print(json.dumps({k: v for k, v in res.items() if not k.startswith(("schema", "rows"))}, ensure_ascii=False, default=str))
