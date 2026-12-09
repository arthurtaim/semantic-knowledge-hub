"""PRE-06 candidate: the CPU time of the def005 call (60 000 unclosed «[[», markdown-it) at different Python stack
depths of the CALLER — the same call, the same text, best of two after a warm-up, one JSON line per depth. From
`backend/`: PYTHONPATH=. python ../reports/m13.1/release/probes/def005_depth.py <file.jsonl>"""

from __future__ import annotations

import json
import sys
import time
from collections.abc import Callable

from app.domain.wikilinks import extract_wikilinks

TEXT = "Текст " + "[[" * 60000 + " конец.\n"


def at_depth(depth: int, call: Callable[[], float]) -> float:
    return call() if depth == 0 else at_depth(depth - 1, call)


def cpu() -> float:
    extract_wikilinks(TEXT)
    best = float("inf")
    for _ in range(2):
        started = time.thread_time()
        extract_wikilinks(TEXT)
        best = min(best, time.thread_time() - started)
    return best


with open(sys.argv[1], "w", encoding="utf-8") as out:
    for depth in range(0, 121, 4):
        out.write(json.dumps({"extra_caller_frames": depth, "cpu_large": at_depth(depth, cpu)}) + "\n")
        out.flush()
