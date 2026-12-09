#!/bin/zsh
S=<audit-evidence>/perf
PY=<audit-tree>/.venv/bin/python
OUT=$S/results/size_sweep.jsonl
QR="Что документ DEMO-BENCH-X говорит о системе SYS-BENCH-HUB и её ежедневной выгрузке?|||research_compare"
QG="Как документ DEMO-BENCH-GX связан с другими документами?|||explain_graph"
for sh in md longline; do for kb in 8 16 32 64 128 256 512; do for cfg in "audit|true" "base|true" "audit|false"; do
  T=${cfg%%|*}; M=${cfg#*|}
  $PY $S/probes/run_with_env.py $T sz_$T "{\"FIXTURES_DIR\":\"$S/corpus/size_${sh}_${kb}\",\"M14_GRAPH_EVIDENCE_ENABLED\":\"$M\"}" -- $PY $S/probes/inproc_measure.py $OUT "${sh}_${kb}_${T}_m14${M}" "$QR" "$QG" > /dev/null 2>&1 || echo "fail $sh $kb $T"
done; done; done
