#!/bin/bash
# M14 legacy evals on feature/m14 HEAD: flag off (default) and M14 on (assistant evals only — the others do not read the flag).
set -u
SP=$1
WT=<worktree>
PY=$WT/.venv/bin/python
cd $WT/backend
export PYTHONPATH=. PYTHONDONTWRITEBYTECODE=1
SUMMARY=$SP/summary.tsv
echo -e "name\texit\twall_s\tcommand" > $SUMMARY
run() {
  name=$1; shift
  echo "=== $name: $*" > $SP/$name.log
  s=$(python3 -c 'import time;print(time.time())')
  "$@" >> $SP/$name.log 2>&1
  rc=$?
  e=$(python3 -c 'import time;print(time.time())')
  w=$(python3 -c "print(round($e-$s,1))")
  echo "=== exit=$rc wall_s=$w" >> $SP/$name.log
  echo -e "$name\t$rc\t$w\t$*" >> $SUMMARY
}
{ echo "python: $PY"; $PY --version; $PY -c 'import app;print(app.__file__)'; git -C $WT rev-parse HEAD; git -C $WT status --porcelain; uname -sm; sysctl -n hw.ncpu; } > $SP/env.txt 2>&1
run kb_validate $PY -m app.tools.kb_validate ../fixtures/knowledge --strict-synthetic --json $SP/kb-validate/validation.json
run work_eval $PY -m app.evaluation.work_eval --out $SP/work-eval
run discovery_eval $PY -m app.evaluation.discovery_eval --cases ../fixtures/relationship_eval/cases.yaml --out $SP/relationship-eval
run assistant_eval_mock_off $PY -m app.evaluation.assistant_eval --kb ../fixtures/m13/knowledge --cases ../fixtures/m13/eval --mode both --provider mock --label m14-off --out $SP/assistant-eval-off
run assistant_eval_mock_on $PY -m app.evaluation.assistant_eval --kb ../fixtures/m13/knowledge --cases ../fixtures/m13/eval --mode m13 --provider mock --label m14-on --out $SP/assistant-eval-on --set m14_graph_evidence_enabled=true
run r63_mock_off $PY -m app.evaluation.assistant_eval --kb ../fixtures/m13_1_relations/knowledge --cases ../fixtures/m13_1_relations/eval --mode m13 --provider mock --label r63-off --out $SP/r63-off
run r63_mock_on $PY -m app.evaluation.assistant_eval --kb ../fixtures/m13_1_relations/knowledge --cases ../fixtures/m13_1_relations/eval --mode m13 --provider mock --label r63-on --out $SP/r63-on --set m14_graph_evidence_enabled=true
run knowledge_eval $PY -m app.evaluation.knowledge_eval --kb ../fixtures/knowledge --cases ../fixtures/eval --label m14-branch --out $SP/knowledge-eval
echo DONE >> $SUMMARY
