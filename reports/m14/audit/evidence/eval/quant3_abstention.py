"""Real data: what makes the scorer's ABSTAIN regex fire in no-answer cases, and how often the same regex fires in
ANSWERABLE cases (where the scorer does not apply it)."""
import json, re
from pathlib import Path
from app.evaluation import m14_eval as ev
S = Path(__file__).parent
TERM_NOTE = re.compile(r"Сведений о «[^»]+» в найденных документах не найдено")
for split in ("dev", "holdout"):
    cases = {c["id"]: c for _, c in ev.load_cases([Path(f"../fixtures/eval/m14_gold_v2/{split}.yaml")])}
    for cfg in ("A", "B"):
        noans_regex, ans_regex, ans_total = [], 0, 0
        for line in open(S / f"raw/{split}_{cfg}.jsonl"):
            rec = json.loads(line); case = cases[rec["case_id"]]; resp = rec["response"]; wf = resp.get("workflow") or {}
            answer = str(resp.get("answer") or "")
            hits = [m.group(0) for m in ev.ABSTAIN.finditer(answer)]
            without_term_notes = TERM_NOTE.sub(" ", answer)
            if case.get("answerable", True):
                ans_total += 1; ans_regex += bool(hits)
            else:
                state_or_empty = wf.get("state") == "insufficient_evidence" or (
                    not resp.get("citations") and not wf.get("links"))
                if not state_or_empty and hits:
                    noans_regex.append((case["id"], len(resp.get("citations") or []),
                                        "only per-term notes" if not ev.ABSTAIN.search(without_term_notes) else "other hit",
                                        [ln.strip()[:110] for ln in answer.splitlines() if ev.ABSTAIN.search(ln)][:3]))
        print(f"== {split} {cfg}: answerable cases whose answer matches ABSTAIN: {ans_regex}/{ans_total}")
        for x in noans_regex:
            print("   no-answer counted as abstained by regex only:", x)
