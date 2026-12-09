"""PRE-06 candidate: the CPU time of `test_def005_unclosed_wikilink_brackets_are_parsed_in_linear_time` (same call,
same `growth_ratio`, same 60 000 unclosed «[[») per round, one JSON line per round. From `backend/`:
    PYTHONPATH=. python ../reports/m13.1/release/probes/def005_load.py --label quiet --rounds 5 --out <file.jsonl>
    PYTHONPATH=. python ../reports/m13.1/release/probes/def005_load.py --label load --until <pid> --out <file.jsonl>
"""

from __future__ import annotations

import argparse
import json
import os
import time

from app.domain.wikilinks import extract_wikilinks
from tests.timing import growth_ratio


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--label", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--rounds", type=int, default=1)
    parser.add_argument("--until", type=int)
    args = parser.parse_args()
    with open(args.out, "a", encoding="utf-8") as out:
        n = 0
        while n < args.rounds or (args.until and _alive(args.until)):
            n += 1
            ratio, small, large = growth_ratio(
                lambda size: extract_wikilinks("Текст " + "[[" * size + " конец.\n"), 60000, repeats=2
            )
            row = {"label": args.label, "round": n, "cpu_small": small, "cpu_large": large, "ratio": ratio,
                   "loadavg_1m": os.getloadavg()[0], "at": time.time()}
            out.write(json.dumps(row) + "\n")
            out.flush()


if __name__ == "__main__":
    main()
