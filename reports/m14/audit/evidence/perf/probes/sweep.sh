#!/bin/zsh
# sweep.sh TREE OUT probe.py shape sizes...
S=<audit-evidence>/perf
TREE=$1; OUT=$2; PROBE=$3; SHAPE=$4; shift 4
for N in "$@"; do
  (cd $S/state && env -i PATH=/usr/bin:/bin HOME=$HOME PYTHONPYCACHEPREFIX=$S/pycache PYTHONPATH=$TREE/backend <audit-tree>/.venv/bin/python $S/probes/$PROBE $SHAPE $N) >> $OUT || echo "{\"shape\":\"$SHAPE\",\"size\":$N,\"error\":true}" >> $OUT
done
