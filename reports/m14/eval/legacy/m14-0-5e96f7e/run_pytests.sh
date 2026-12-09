#!/bin/bash
set -u
SP=<scratch>/m14/eval/pytest
mkdir -p $SP
cd <worktree>/backend
export PYTHONPATH=.
PY=../.venv/bin/python
SUM=$SP/summary.tsv
echo -e "name\texit\twall_s\tlast_line\tcommand" > $SUM
run() {
  name=$1; shift
  s=$(python3 -c 'import time;print(time.time())')
  $PY -m pytest -p no:cacheprovider -q -rs --durations=5 --junitxml=$SP/$name.xml "$@" > $SP/$name.log 2>&1
  rc=$?
  e=$(python3 -c 'import time;print(time.time())')
  w=$(python3 -c "print(round($e-$s,1))")
  last=$(grep -E "passed|failed|error" $SP/$name.log | tail -1)
  echo -e "$name\t$rc\t$w\t$last\tpytest -p no:cacheprovider -q $*" >> $SUM
}
run r63_typed_relations tests/test_m131_r6_typed_relations.py
run r4_evidence_focus tests/test_m131_r4_evidence_focus.py
run claim_attribution tests/test_m131_claim_attribution.py
run r6_frequency_attribution tests/test_m131_r6_frequency_attribution.py
run pre02_round5_grammar_secrets tests/test_pre02_round5_grammar_secrets.py
run def005_wikilink_linear "tests/test_m12_def005_impact_bounds.py::test_def005_unclosed_wikilink_brackets_are_parsed_in_linear_time"
run r5_timing_method tests/test_m131_r5_timing_method.py
run aud01_attribution_linear tests/test_m131_aud01_attribution_linear.py
run aud02_relation_roles tests/test_m131_aud02_relation_roles.py
echo DONE >> $SUM
