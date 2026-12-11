#!/bin/bash
# M14.0 R3 deterministic baselines. Outputs only into the scratchpad; never into tracked report folders.
set -u
SP=<scratch>/m14/eval
WT=<worktree>
PY=$WT/.venv/bin/python
[ -x "$PY" ] || PY=<main-checkout>/.venv/bin/python
cd $WT/backend
export PYTHONPATH=.
SUMMARY=$SP/summary.tsv
echo -e "name\texit\twall_s\tcommand" > $SUMMARY
run() {
  name=$1; shift
  echo "=== $name: $*" | tee $SP/$name.log
  s=$(python3 -c 'import time;print(time.time())')
  "$@" >> $SP/$name.log 2>&1
  rc=$?
  e=$(python3 -c 'import time;print(time.time())')
  w=$(python3 -c "print(round($e-$s,1))")
  echo "=== exit=$rc wall_s=$w" >> $SP/$name.log
  echo -e "$name\t$rc\t$w\t$*" >> $SUMMARY
}
echo "python: $PY" > $SP/env.txt; $PY --version >> $SP/env.txt; $PY -c 'import app;print(app.__file__)' >> $SP/env.txt
git -C $WT rev-parse HEAD >> $SP/env.txt; git -C $WT status --porcelain >> $SP/env.txt; uname -a >> $SP/env.txt; sysctl -n hw.ncpu >> $SP/env.txt
run knowledge_eval $PY -m app.evaluation.knowledge_eval --kb ../fixtures/knowledge --cases ../fixtures/eval --label m14-0-baseline --out $SP/knowledge-eval
run work_eval $PY -m app.evaluation.work_eval --out $SP/work-eval
run discovery_eval $PY -m app.evaluation.discovery_eval --cases ../fixtures/relationship_eval/cases.yaml --out $SP/relationship-eval
run assistant_eval_mock $PY -m app.evaluation.assistant_eval --kb ../fixtures/m13/knowledge --cases ../fixtures/m13/eval --mode both --provider mock --label m14-0-mock --out $SP/assistant-eval
run r63_assistant_mock $PY -m app.evaluation.assistant_eval --kb ../fixtures/m13_1_relations/knowledge --cases ../fixtures/m13_1_relations/eval --mode m13 --provider mock --label r63-mock --out $SP/r63-assistant
run kb_validate $PY -m app.tools.kb_validate ../fixtures/knowledge --strict-synthetic --json $SP/kb-validate/validation.json
echo DONE >> $SUMMARY
