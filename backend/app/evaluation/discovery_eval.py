"""M10 relationship discovery evaluation (docs/RELATIONSHIP_DISCOVERY.md «Оценка») — SCRIPTED_ONLY: no live model.

1. The deterministic rule extractor on labelled synthetic examples (fixtures/relationship_eval/cases.yaml), per split
   (train / dev / eval / holdout2 — holdout2 is the frozen hold-out; eval is dev-quality, see SPLITS): entity and relation precision /
   recall / F1, explicit-negation violations, ambiguous-resolution errors, unsupported-evidence rate, candidates per
   document. A predicted relation that the text does not state is a false positive.
2. The verification layer (extract_model: quote, one sentence, predicate, clause / negation / hedge checks over the
   source sentence, domain / range) against a hostile model double: for every example it proposes the true relations,
   the denied ones turned positive, every true pair with a predicate the text does not state, and one invented relation
   with an invented quote; whatever survives verification is counted — an invented, denied or swapped-predicate
   relation that survives is a false positive.
No thresholds are asserted here: the numbers are a measured baseline. Usage:
    python -m app.evaluation.discovery_eval --cases ../fixtures/relationship_eval/cases.yaml --out ../reports/relationship-eval
"""

from __future__ import annotations

import argparse
import asyncio
import json
import time
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import yaml

from app.adapters.ai.base import RelationDiscoveryRequest
from app.domain.entities import EntityKind, entity_id, locate_quote, normalize_label
from app.services.relationship_discovery.extract import Registry, SourceText, extract_model, extract_rules

MODE = "SCRIPTED_ONLY"
# `eval` was written in the same commit as an extractor change (not provably independent: dev-quality); `holdout2` was
# frozen in a commit of its own before the post-audit fixes and is the hold-out reported as such.
SPLITS = ("train", "dev", "eval", "holdout2")
EXTRACTOR = "rules (app/services/relationship_discovery/extract.py)"


def load_cases(path: Path) -> list[dict[str, Any]]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not data.get("synthetic"):
        raise SystemExit("evaluation cases must be marked synthetic: true")
    return list(data["cases"])


def registry_for(case: dict[str, Any]) -> Registry:
    registry = Registry()
    for item in case.get("registry") or []:
        kind = EntityKind(item["kind"])
        registry.add(
            entity_id(kind, item["key"]),
            kind.value,
            item["key"],
            (item["name"], *(item.get("aliases") or [])),
        )
    return registry


def _triples(items: Iterable[list[str]]) -> set[tuple[str, str, str]]:
    return {(normalize_label(i[0]), i[1], normalize_label(i[2])) for i in items}


def _prf(tp: int, fp: int, fn: int) -> dict[str, float | int]:
    precision = tp / (tp + fp) if tp + fp else 1.0
    recall = tp / (tp + fn) if tp + fn else 1.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
    }


def evaluate_case(case: dict[str, Any]) -> dict[str, Any]:
    text = str(case["text"])
    source = SourceText(case["id"], "eval", "approved", case["id"], text)
    found = extract_rules(source, registry_for(case))
    predicted = {
        (normalize_label(c.subject.label), c.predicate, normalize_label(c.object.label)): c
        for c in found.candidates
    }
    gold = _triples(case.get("relations") or [])
    negatives = _triples(case.get("negatives") or [])
    uncertain_gold = {
        (normalize_label(r[0]), r[1], normalize_label(r[2]))
        for r in case.get("relations") or []
        if len(r) > 3 and r[3] == "uncertain"
    }
    pred_entities = {(normalize_label(m.label), m.kind) for m in found.mentions}
    gold_entities = {(normalize_label(e[0]), e[1]) for e in case.get("entities") or []}
    ambiguous = {normalize_label(a) for a in case.get("ambiguous") or []}
    ambiguity_errors = sum(
        1 for m in found.mentions if normalize_label(m.label) in ambiguous and m.resolution == "resolved"
    )
    unsupported = 0
    for cand in found.candidates:
        span = locate_quote(cand.excerpt, text)
        excerpt = normalize_label(cand.excerpt)
        if (
            span is None
            or normalize_label(cand.subject.label) not in excerpt
            or normalize_label(cand.object.label) not in excerpt
        ):
            unsupported += 1
    return {
        "id": case["id"],
        "split": case["split"],
        "domain": case.get("domain"),
        "relations": {
            "tp": len(gold & set(predicted)),
            "fp": len(set(predicted) - gold),
            "fn": len(gold - set(predicted)),
        },
        "false_positives": sorted("|".join(t) for t in set(predicted) - gold),
        "false_negatives": sorted("|".join(t) for t in gold - set(predicted)),
        "negation_violations": sorted("|".join(t) for t in negatives & set(predicted)),
        "uncertain_marked": sum(
            1 for t in uncertain_gold if t in predicted and predicted[t].certainty == "uncertain"
        ),
        "uncertain_gold": len(uncertain_gold & set(predicted)),
        "entities": {
            "tp": len(gold_entities & pred_entities),
            "fp": len(pred_entities - gold_entities),
            "fn": len(gold_entities - pred_entities),
        },
        "ambiguity_checks": len(ambiguous),
        "ambiguity_errors": ambiguity_errors,
        "unsupported": unsupported,
        "candidates": len(found.candidates),
        "negatives_detected": len(found.negatives),
    }


class _HostileModel:
    """Proposes the true relations (quote = the whole text), the denied ones turned positive and one invented relation
    with a quote that is not in the text — the verification layer must keep only the first group."""

    supports_relationship_discovery = True

    def __init__(self, case: dict[str, Any]) -> None:
        self.case = case

    async def discover_relations(self, request: RelationDiscoveryRequest) -> str:
        text = str(self.case["text"]).rstrip(".")
        kinds = {normalize_label(e[0]): e[1] for e in self.case.get("entities") or []}

        def offer(subject: str, predicate: str, obj: str) -> dict[str, Any]:
            return {
                "subject": subject,
                "subject_kind": kinds.get(normalize_label(subject)),
                "predicate": predicate,
                "object": obj,
                "object_kind": kinds.get(normalize_label(obj)),
                "quote": text,
                "confidence": 0.9,
            }

        relations = [offer(r[0], r[1], r[2]) for r in self.case.get("relations") or []]
        relations += [offer(r[0], r[1], r[2]) for r in self.case.get("negatives") or []]
        for r in self.case.get("relations") or []:  # the true pair with a predicate the text does not state
            wrong = next(p for p in ("reads_from", "writes_to", "applies_to", "has_attribute") if p != r[1])
            relations.append(offer(r[0], wrong, r[2]))
        relations.append(
            {
                "subject": "INT-GHOST-EVAL",
                "subject_kind": "integration",
                "predicate": "writes_to",
                "object": "DS-GHOST-EVAL",
                "object_kind": "dataset",
                "quote": "INT-GHOST-EVAL writes secrets into DS-GHOST-EVAL",
                "confidence": 0.99,
            }
        )
        return json.dumps({"relations": relations}, ensure_ascii=False)


def verification_check(cases: list[dict[str, Any]]) -> dict[str, Any]:
    invented = invented_kept = denied = denied_kept = true_offered = true_kept = swapped = swapped_kept = 0
    for case in cases:
        source = SourceText(case["id"], "eval", "approved", case["id"], str(case["text"]))
        registry = registry_for(case)  # only what the case says is already verified — never the gold labels
        result = asyncio.run(
            extract_model(source, registry, _HostileModel(case), provider_name="hostile-double")
        )
        kept = {
            (normalize_label(c.subject.label), c.predicate, normalize_label(c.object.label))
            for c in result.candidates
        }
        gold = _triples(case.get("relations") or [])
        negatives = _triples(case.get("negatives") or [])
        true_offered += len(gold)
        true_kept += len(gold & kept)
        denied += len(negatives)
        denied_kept += len(negatives & kept)
        invented += 1
        invented_kept += sum(1 for t in kept if "ghost-eval" in t[0])
        pairs = {(t[0], t[2]) for t in gold}
        swapped += len(gold)
        swapped_kept += sum(1 for t in kept - gold if (t[0], t[2]) in pairs)
    return {
        "invented_offered": invented,
        "invented_kept": invented_kept,
        "denied_offered": denied,
        "denied_kept": denied_kept,
        "true_offered": true_offered,
        "true_kept": true_kept,
        "swapped_predicate_offered": swapped,
        "swapped_predicate_kept": swapped_kept,
        "false_positives_from_model": invented_kept + denied_kept + swapped_kept,
    }


def aggregate(results: list[dict[str, Any]]) -> dict[str, Any]:
    rel = {k: sum(r["relations"][k] for r in results) for k in ("tp", "fp", "fn")}
    ent = {k: sum(r["entities"][k] for r in results) for k in ("tp", "fp", "fn")}
    candidates = sum(r["candidates"] for r in results)
    checks = sum(r["ambiguity_checks"] for r in results)
    return {
        "cases": len(results),
        "relations": _prf(rel["tp"], rel["fp"], rel["fn"]),
        "entities": _prf(ent["tp"], ent["fp"], ent["fn"]),
        "negation_violations": sum(len(r["negation_violations"]) for r in results),
        "ambiguous_resolution_error_rate": round(sum(r["ambiguity_errors"] for r in results) / checks, 4)
        if checks
        else None,
        "ambiguity_checks": checks,
        "unsupported_evidence_rate": round(sum(r["unsupported"] for r in results) / candidates, 4)
        if candidates
        else 0.0,
        "candidates_per_document": round(candidates / len(results), 3) if results else 0.0,
        "uncertain_marked": f"{sum(r['uncertain_marked'] for r in results)} / {sum(r['uncertain_gold'] for r in results)}",
    }


def run(cases_path: Path, out: Path | None) -> dict[str, Any]:
    cases = load_cases(cases_path)
    started = time.perf_counter()
    results = [evaluate_case(c) for c in cases]
    elapsed = time.perf_counter() - started
    report: dict[str, Any] = {
        "mode": MODE,
        "extractor": EXTRACTOR,
        "cases_file": str(cases_path),
        "cases": len(cases),
        "splits": {
            split: aggregate([r for r in results if r["split"] == split])
            for split in SPLITS
            if any(r["split"] == split for r in results)
        },
        "all": aggregate(results),
        "verification": verification_check(cases),
        "runtime_seconds": round(elapsed, 3),
        "review_time": "not measured (no reviewer study in this prototype)",
        "per_case": results,
    }
    if out is not None:
        out.mkdir(parents=True, exist_ok=True)
        (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        (out / "report.md").write_text(render(report), encoding="utf-8")
    return report


def render(report: dict[str, Any]) -> str:
    lines = [
        "# Relationship discovery evaluation",
        "",
        f"Mode: **{report['mode']}** (no live language model). Extractor: {report['extractor']}. Cases: {report['cases']}.",
        "",
        "| Split | Cases | Relations P / R / F1 | Entities P / R / F1 | Negation violations | Ambiguity errors | Unsupported evidence | Candidates / doc |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for name in (*[s for s in SPLITS if s in report["splits"]], "all"):
        m = report["splits"][name] if name != "all" else report["all"]
        r, e = m["relations"], m["entities"]
        amb = (
            "—"
            if m["ambiguous_resolution_error_rate"] is None
            else f"{m['ambiguous_resolution_error_rate']} of {m['ambiguity_checks']}"
        )
        lines.append(
            f"| {name}{' (hold-out)' if name == 'holdout2' else ' (dev-quality)' if name == 'eval' else ''} | {m['cases']} | {r['precision']} / {r['recall']} / {r['f1']} "
            f"(tp {r['tp']}, fp {r['fp']}, fn {r['fn']}) | {e['precision']} / {e['recall']} / {e['f1']} | "
            f"{m['negation_violations']} | {amb} | {m['unsupported_evidence_rate']} | {m['candidates_per_document']} |"
        )
    v = report["verification"]
    lines += [
        "",
        "## Verification against a hostile model double",
        "",
        f"- invented relations offered {v['invented_offered']}, kept **{v['invented_kept']}**",
        f"- denied relations offered as positive {v['denied_offered']}, kept **{v['denied_kept']}**",
        f"- true pairs with a predicate the text does not state offered {v['swapped_predicate_offered']}, "
        f"kept **{v['swapped_predicate_kept']}**",
        f"- true relations offered {v['true_offered']}, kept {v['true_kept']}",
        "",
        "## False positives and misses",
        "",
    ]
    for case in report["per_case"]:
        if case["false_positives"] or case["false_negatives"] or case["negation_violations"]:
            lines.append(
                f"- `{case['id']}` ({case['split']}): FP {case['false_positives'] or '—'}; FN {case['false_negatives'] or '—'}"
                + (
                    f"; NEGATION VIOLATED {case['negation_violations']}"
                    if case["negation_violations"]
                    else ""
                )
            )
    lines += ["", f"Review time: {report['review_time']}. Runtime: {report['runtime_seconds']} s.", ""]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)
    report = run(args.cases, args.out)
    print(render(report).split("## False positives")[0])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
