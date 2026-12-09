"""Audit: two AiProposalStore instances (two 'workers') race insert_keyed on one file; then legacy-DB migration."""
import sqlite3, sys, tempfile, threading
from pathlib import Path
import app
from app.services.ai_workflows import AiProposalStore, AiProposal
from app.orchestration.keys import ProposalKeyStore
print("app from", app.__file__)

def mk(i):
    return AiProposal.model_validate({"id": f"AIP-{i:016x}", "kind": "draft_from_prompt", "status": "suggested",
        "created_at": f"2026-12-07T00:00:{i % 60:02d}+00:00", "summary": "s", "items": [], "base": {}, "mode": "mock"})

d = Path(tempfile.mkdtemp())
path = d / "state.sqlite3"
stores = [AiProposalStore(path), AiProposalStore(path)]
results, errors = [], []
barrier = threading.Barrier(20)
def worker(i):
    barrier.wait()
    try:
        results.append(stores[i % 2].insert_keyed("alice", mk(i), None, "K").id)
    except Exception as e:
        errors.append(repr(e))
ts = [threading.Thread(target=worker, args=(i,)) for i in range(20)]
[t.start() for t in ts]; [t.join() for t in ts]
with sqlite3.connect(path) as c:
    rows = c.execute("select id,status from ai_proposals where request_key='K'").fetchall()
print("distinct returned ids:", len(set(results)), "errors:", errors[:3], "rows with key:", len(rows))
# cross-actor: bob with the same key gets his own proposal, never alice's
b = stores[0].insert_keyed("bob", mk(99), None, "K").id
print("bob gets alice's?", b in set(results), "| bob find_open alice key ->", stores[0].find_open_by_key("bob", "K").id == b)

# legacy M13 DB with duplicate-looking rows (same actor, open, same prompt) -> startup migration
p2 = d / "legacy.sqlite3"
with sqlite3.connect(p2) as c:
    c.execute("CREATE TABLE ai_proposals (id TEXT PRIMARY KEY, actor TEXT NOT NULL, kind TEXT NOT NULL, status TEXT NOT NULL, prompt_hash TEXT, created_at TEXT NOT NULL, decided_at TEXT, proposal_json TEXT NOT NULL)")
    for i in range(3):
        c.execute("INSERT INTO ai_proposals VALUES (?,?,?,?,?,?,?,?)", (f"AIP-{i:016x}", "alice", "draft_from_prompt", "suggested", "h", "2026", None, mk(i).model_dump_json()))
s = AiProposalStore(p2); ks = ProposalKeyStore(p2)
with sqlite3.connect(p2) as c:
    print("legacy migration ok; index:", c.execute("select sql from sqlite_master where name='ai_proposals_open_request_key'").fetchone()[0][:60], "| null keys:", c.execute("select count(*) from ai_proposals where request_key is null").fetchone()[0])
ks.close()
