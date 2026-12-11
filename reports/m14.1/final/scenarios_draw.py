"""M14 final (owner order 2026-12-11, items 7–8): the twelve deep scenarios, fixed before any run of the series.

One case per scenario. A pool is the development cases (fixtures/eval/m14_gold_v2/dev.yaml, fixtures/eval/m14_1/dev.yaml)
that match the scenario by their gold fields; the 30 cases of the M14.1 live series are excluded (the M14 final fixes
were derived from their facts). A pool is drawn with SEED in the order of SCENARIOS, without repeats. Scenario 1 has no
development case: its only member is MF-S01-001 (fixtures/eval/m14_final/scenarios.yaml), written before the draw.

Run from backend/: python ../reports/m14.1/final/scenarios_draw.py  → prints the table and writes scenarios_12.json."""

import json
import random
import re
from pathlib import Path

import yaml

SEED = 20261211
HERE = Path(__file__).resolve().parent
SEEN = set(  # reports/m14.1/live/PREREG_LIVE_SERIES.md: pilot 10 + new 20
    [
        "M141-D-001",
        "M141-D-008",
        "M141-D-020",
        "M141-D-030",
        "M141-D-040",
        "M141-D-052",
        "G2-D-014",
        "G2-D-041",
        "G2-D-054",
        "G2-D-067",
        "M141-D-034",
        "M141-D-035",
        "G2-D-045",
        "G2-D-049",
        "M141-D-023",
        "M141-D-024",
        "G2-D-033",
        "G2-D-040",
        "G2-D-056",
        "G2-D-057",
        "G2-D-058",
        "M141-D-042",
        "M141-D-044",
        "M141-D-049",
        "M141-D-018",
        "M141-D-019",
        "G2-D-070",
        "G2-D-078",
        "M141-D-058",
        "G2-D-004",
    ]
)


def load(path: str) -> list[dict]:
    with open(path, encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    return data if isinstance(data, list) else data["cases"]


def ans(c: dict) -> bool:
    return bool(c.get("answerable", True))


def asks(c: dict, rx: str) -> bool:
    return re.search(rx, c["question"], re.I) is not None


def items(c: dict) -> list[dict]:
    out = []
    for fact in c.get("required") or []:
        for alt in fact.get("any_of") or []:
            out += [a for a in (alt if isinstance(alt, list) else [alt]) if isinstance(a, dict)]
    return out


def quoted_docs(c: dict) -> set[str]:
    return {a["doc"] for a in items(c) if a.get("doc") and a.get("quote")}


def graph_items(c: dict) -> list[dict]:
    return [a for a in items(c) if "edge" in a or "link" in a]


def predicates(c: dict) -> set[str]:
    return {str(x.get("predicate")) for x in c.get("claims") or []}


FLOW_PREDICATES = {
    "depends_on",
    "sends_data_to",
    "data_flow_to",
    "passes_data_to",
    "sends_readings_directly_to",
}
SCENARIOS = [  # (id, name, member rule)
    ("S01", "назначение", lambda c: ans(c) and asks(c, r"назначени|для чего|зачем|\bpurpose\b")),
    (
        "S02",
        "многодокументный вопрос",
        lambda c: (
            ans(c)
            and c["group"] in ("text", "context")
            and c.get("conflict") in (None, "none")
            and len(quoted_docs(c)) >= 2
        ),
    ),
    (
        "S03",
        "ограничение интеграции",
        lambda c: ans(c) and asks(c, r"огранич|лимит|\blimit|не более|максимал|порог|threshold"),
    ),
    ("S04", "направление потока", lambda c: ans(c) and c["group"] == "direction"),
    (
        "S05",
        "многошаговый путь",
        lambda c: ans(c) and c["group"] == "paths" and bool(c.get("paths_required")),
    ),
    (
        "S06",
        "функциональная зависимость и поток данных",
        lambda c: ans(c) and (bool(predicates(c) & FLOW_PREDICATES) or asks(c, r"завис|depend")),
    ),
    ("S07", "неоднозначное имя", lambda c: ans(c) and c["group"] == "resolution"),
    ("S08", "реальное противоречие", lambda c: c.get("conflict") == "real"),
    (
        "S09",
        "текущее / историческое / плановое",
        lambda c: ans(c) and any("time" in x for x in c.get("claims") or []),
    ),
    # the gold `excluded` field: the user names a document not to rely on (`hidden` is access, `scope` is «only X»)
    ("S10", "явное исключение источника", lambda c: bool(c.get("excluded"))),
    ("S11", "недостаточный ответ", lambda c: not ans(c)),
    (
        "S12",
        "сложный вопрос: текст + граф",
        lambda c: (
            ans(c) and len(c.get("required") or []) >= 2 and bool(quoted_docs(c)) and bool(graph_items(c))
        ),
    ),
]


def main() -> None:
    dev = load("../fixtures/eval/m14_gold_v2/dev.yaml") + load("../fixtures/eval/m14_1/dev.yaml")
    final = load("../fixtures/eval/m14_final/scenarios.yaml")
    rng = random.Random(SEED)  # noqa: S311 — a reproducible draw, not a secret
    chosen: list[str] = []
    rows = []
    for sid, name, rule in SCENARIOS:
        pool = sorted(c["id"] for c in dev if rule(c) and c["id"] not in SEEN and c["id"] not in chosen)
        if not pool:
            pool = sorted(c["id"] for c in final if rule(c))
        pick = rng.choice(pool)
        chosen.append(pick)
        rows.append({"scenario": sid, "name": name, "pool": len(pool), "case": pick})
    assert len(set(chosen)) == 12
    for r in rows:
        print(f"| {r['scenario']} | {r['name']} | {r['pool']} | {r['case']} |")
    print("IDS", " ".join(chosen))
    (HERE / "scenarios_12.json").write_text(
        json.dumps({"seed": SEED, "excluded": sorted(SEEN), "scenarios": rows}, ensure_ascii=False, indent=2)
        + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
