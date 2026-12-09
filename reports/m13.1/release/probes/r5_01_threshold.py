"""AUD-14: the distribution of the R5-01 CPU times that sets the test's absolute bound (owner decision 2026-12-08).

Measures exactly what `test_r5_01_relation_grammar_is_linear_at_the_limit` measures — the same shapes, the same child
interpreter, the same minimum of three process-CPU readings after a warm-up (`_growth`) — once per round, and writes
one JSON line per shape and round. `--old` measures instead the expressions of main before PRE-02 round 5 (the
superlinear variant the bound must still catch) on the test's large input and on a 16x shorter one.

From `backend/` of the measured tree:
    PYTHONPATH=. python ../reports/m13.1/release/probes/r5_01_threshold.py --label quiet --rounds 5 --out <file.jsonl>
    PYTHONPATH=. python ../reports/m13.1/release/probes/r5_01_threshold.py --label old --old --out <file.jsonl>
    PYTHONPATH=. python ../reports/m13.1/release/probes/r5_01_threshold.py --label load --until <pid> --out <file.jsonl>
"""

from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path

import app
from tests import test_pre02_round5_grammar_secrets as r5
from tests.timing import GROWTH_FACTOR

SETUP = "from app.services.relationship_discovery import extract"
OLD = {"NEGATION_RE": "OLD_NEGATION_RE", "CLAIM_FRAME_RE": "OLD_CLAIM_FRAME_RE", "FRAME_REFUTED_RE": "OLD_FRAME_REFUTED_RE"}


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
    parser.add_argument("--until", type=int, help="repeat rounds while this process runs (the load)")
    parser.add_argument("--old", action="store_true")
    args = parser.parse_args()
    assert Path(app.__file__).resolve().parents[1] == Path.cwd().resolve(), app.__file__  # the measured tree's app
    large_shapes = r5.GRAMMAR_SHAPES
    small_shapes = r5._grammar_shapes(r5.AT_THE_LIMIT // GROWTH_FACTOR)
    with open(args.out, "a", encoding="utf-8") as out:
        if args.old:
            short = r5._grammar_shapes(r5.AT_THE_LIMIT // 16)
            for shape, (name, large) in sorted(large_shapes.items()):
                setup = f"from tests.test_pre02_round5_grammar_secrets import {OLD[name]} as OLD"
                at_16 = r5._seconds(setup, short[shape][1], "list(OLD.finditer(text))")
                at_limit = r5._seconds(setup, large, "list(OLD.finditer(text))")  # inf past r5.DEADLINE
                row = {"label": args.label, "shape": shape, "regex": OLD[name], "cpu_at_limit_div16": at_16,
                       "cpu_at_limit": None if at_limit == float("inf") else at_limit, "deadline": r5.DEADLINE}
                out.write(json.dumps(row, ensure_ascii=False) + "\n")
                out.flush()
            return
        round_no = 0
        while round_no < args.rounds or (args.until and _alive(args.until)):
            round_no += 1
            load = os.getloadavg()[0]
            for shape, (name, large) in sorted(large_shapes.items()):
                low, high = r5._growth(SETUP, small_shapes[shape][1], large, f"list(extract.{name}.finditer(text))")
                row = {"label": args.label, "round": round_no, "shape": shape, "regex": name, "cpu_small": low,
                       "cpu_large": high, "ratio": high / max(low, 1e-4), "loadavg_1m": load, "at": time.time()}
                out.write(json.dumps(row, ensure_ascii=False) + "\n")
                out.flush()


if __name__ == "__main__":
    main()
