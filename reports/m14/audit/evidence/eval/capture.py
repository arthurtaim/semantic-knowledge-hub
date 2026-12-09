"""Auditor harness: the SAME environment/request as m14_eval.run_config, but the raw responses are kept (JSONL) so
that the scorer's decisions can be inspected case by case. Read-only on the worktree (corpus copied to a tempdir)."""
import json, sys
from pathlib import Path
from app.evaluation import m14_eval as ev
from app.evaluation.assistant_eval import _Egress
kb = Path("../fixtures/knowledge")
out = Path(sys.argv[1])
configs = sys.argv[2].split(",")
for split in ("dev", "holdout"):
    cases = ev.load_cases([Path(f"../fixtures/eval/m14_gold_v2/{split}.yaml")])
    for name in configs:
        with _Egress(), ev._environment(kb, "mock", ev.CONFIGS[name]) as env, \
                (out / f"{split}_{name}.jsonl").open("w", encoding="utf-8") as fh:
            for _, case in cases:
                env.repository.hidden = {str(d) for d in case.get("hidden") or []}
                r = env.client.post("/api/assistant/ask", json=ev._request(case))
                fh.write(json.dumps({"case_id": case["id"], "status": r.status_code,
                                     "response": r.json() if r.status_code == 200 else r.text},
                                    ensure_ascii=False) + "\n")
                env.repository.hidden = set()
        print("done", split, name)
