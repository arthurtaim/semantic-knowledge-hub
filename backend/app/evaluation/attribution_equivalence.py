"""AUD-01 remediation: the linear `governance()` decides exactly as a reference version of `app/domain/attribution.py`.

Usage (from `backend/`, offline, synthetic text only):

    git show c0bdbcf:backend/app/domain/attribution.py > /tmp/attribution_ref.py
    python -m app.evaluation.attribution_equivalence /tmp/attribution_ref.py --texts 200000 --seed 1

Random short sentences from relation words, names, conjunctions, punctuation, brackets and whitespace — joined with
and without spaces, so long tokens and brackets inside them occur — go through `governance()` and `roles()` of both
modules; every difference is printed. c0bdbcf is the first AUD-01 fix: the same decisions, read per relation word.
"""

from __future__ import annotations

import argparse
import importlib.util
import random
import sys
from pathlib import Path
from types import ModuleType

from app.domain import attribution
from app.services.quality_review import _KEY_RE

PIECES = (
    "вместо", "взамен", "согласно", "по данным", "по  данным", "see", "See", "see also", "according to", "заменяет",
    "replaces", "см.", "смотри", "как описано в", "в отличие от", "противоречит", "регламенту", "документе", "runbook",
    "мониторинга", "набор", "a", "x", "обновляется", "ежечасно", "SYN-A", "SYN-B", "SYN-REG-001", "[[SYN-C]]",
    "DEMO-INT-001", "и", "или", "and", "or", ",", ";", ".", ":", "(", ")", "(x)", "(see", "below)", "/", "»", "«", "-",
    "—",
)  # fmt: skip
SEPARATORS = (" ", "", "", "", "  ", "\t", "\n", " ,", ", ", "(", ")")


def _load(path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location("attribution_reference", path)
    if spec is None or spec.loader is None:
        raise SystemExit(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def compare(reference: ModuleType, texts: int, seed: int) -> int:
    rng = random.Random(seed)  # noqa: S311 - reproducible synthetic text, not security
    differences = 0
    for _ in range(texts):
        text = "".join(rng.choice(PIECES) + rng.choice(SEPARATORS) for _ in range(rng.randint(1, 14)))
        names = [m.span() for m in _KEY_RE.finditer(text)]
        old, new = reference.governance(text, names), attribution.governance(text, names)
        old_free, old_mentions = reference.roles(text, _KEY_RE)
        new_free, new_mentions = attribution.roles(text, _KEY_RE)
        same_roles = [m.span() for m in old_free] == [
            m.span() for m in new_free
        ] and old_mentions == new_mentions
        if old != new or not same_roles:
            differences += 1
            if differences <= 20:
                print(f"DIFF {text!r}: governance {old} → {new}; roles equal: {same_roles}")
    return differences


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument(
        "reference", type=Path, help="a copy of app/domain/attribution.py from another commit"
    )
    parser.add_argument("--texts", type=int, default=200_000)
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args(argv)
    differences = compare(_load(args.reference), args.texts, args.seed)
    print(f"texts {args.texts} seed {args.seed} differences {differences}")
    return 1 if differences else 0


if __name__ == "__main__":
    sys.exit(main())
