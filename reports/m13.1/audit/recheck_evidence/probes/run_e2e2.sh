#!/bin/bash
# sequential end-to-end probes up to the 512 Ki character limit: TREE PORT OUT
R=$(dirname "$0"); PY=${SKH_PY:-python3}
tree=$1; port=$2; out=$3
$PY $R/probe_onboard2.py "$tree" "$port" ws_gap 40000 80000 160000 320000 500000 >> "$out"
for s in free_dupes chain free_many each_governed ws_gap_unicode words_one_token random_1; do
  $PY $R/probe_onboard2.py "$tree" "$port" "$s" 125000 250000 500000 >> "$out"
done
echo DONE >> "$out"
