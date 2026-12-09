"""PRE-06: the def005 measurement as the test makes it after the fix — `tests.timing.growth_ratio_in_child` on 15 000 /
60 000 unclosed «[[» — repeated RUNS times, optionally next to BURNERS busy processes (`while True: pass`, one per
process) and optionally against the parser BEFORE DEF-M12-005 (`git show a3bd88f^:backend/app/domain/wikilinks.py`,
where `]]` was searched to the end of the text: quadratic on unclosed «[[»). One JSON line per run.

From `backend/`:
    PYTHONPATH=. python ../reports/m13.1/release/probes/def005_child.py <out.jsonl> <label> <runs> [burners] [old.py]
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time

from tests.timing import growth_ratio_in_child

CURRENT = "from app.domain.wikilinks import extract_wikilinks"


def old_setup(path: str) -> str:
    return (
        "import importlib.util, sys\n"
        f"spec = importlib.util.spec_from_file_location('old_wikilinks', {path!r})\n"
        "old = importlib.util.module_from_spec(spec)\n"
        "sys.modules['old_wikilinks'] = old  # a dataclass looks its module up while the class is built\n"
        "spec.loader.exec_module(old)\n"
        "extract_wikilinks = old.extract_wikilinks\n"
    )


def main() -> None:
    out, label, runs = sys.argv[1], sys.argv[2], int(sys.argv[3])
    burners = int(sys.argv[4]) if len(sys.argv) > 4 else 0
    setup = old_setup(os.path.abspath(sys.argv[5])) if len(sys.argv) > 5 else CURRENT
    busy = [subprocess.Popen([sys.executable, "-c", "while True: pass"]) for _ in range(burners)]
    try:
        time.sleep(3 if burners else 0)  # let the load settle
        with open(out, "a", encoding="utf-8") as sink:
            for run in range(runs):
                started = time.perf_counter()
                ratio, small, large = growth_ratio_in_child(
                    setup, "extract_wikilinks('Текст ' + '[[' * n + ' конец.\\n')", 60000
                )
                sink.write(
                    json.dumps(
                        {
                            "label": label,
                            "run": run,
                            "burners": burners,
                            "cpu_small": small,
                            "cpu_large": large,
                            "ratio": ratio,
                            "wall": round(time.perf_counter() - started, 2),
                            "load1": round(os.getloadavg()[0], 1),
                        }
                    )
                    + "\n"
                )
                sink.flush()
    finally:
        for proc in busy:
            proc.kill()


if __name__ == "__main__":
    main()
