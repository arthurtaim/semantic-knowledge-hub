"""Recompute cases_sha / corpus_sha with the module's own _sha and compare with the committed JSON meta."""
import json, subprocess
from pathlib import Path
from app.evaluation import m14_eval as ev
ROOT = Path("<audit-tree>")
for label in ("dev", "holdout"):
    meta = json.load(open(ROOT / f"reports/m14/eval/{label}.json"))["meta"]
    p = ROOT / f"fixtures/eval/m14_gold_v2/{label}.yaml"
    print(label, "committed cases_sha", meta["cases_sha"], "recomputed", ev._sha(p),
          "corpus committed", meta["corpus_sha"], "recomputed", ev._sha(ROOT / "fixtures/knowledge"),
          "commit", meta["commit"][:7], "dirty", meta["dirty"], "at", meta["at"])
# first commit that contains each gold file
for f in ("dev.yaml", "holdout.yaml", "RUBRIC.md", "ANNOTATION_LOG.md"):
    out = subprocess.run(["git", "-C", str(ROOT), "log", "--diff-filter=A", "--format=%h %ad", "--date=iso", "--",
                          f"fixtures/eval/m14_gold_v2/{f}"], capture_output=True, text=True).stdout.strip()
    print("added in:", f, out)
