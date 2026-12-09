"""Tag study of the demo knowledge base (read-only analysis; changes nothing in documents, search or the stand).

Input: `tags_snapshot.json` next to this file — 84 synthetic documents and 9 entities read from the demo stand with
GET requests on 2026-12-09 (app commit eb04832). Output: `tag_study_results.json` and `tag_aliases_proposal.csv`.

Run from the repository root:
    PYTHONPATH=backend .venv/bin/python reports/docs-governance/tag-study/tag_study.py

The rules are deterministic and deliberately simple; every finding is a CANDIDATE for a person to confirm. It reuses
the application's own `fold` / `stem` (backend/app/domain/text.py), the search dictionary
(backend/app/search_dictionary/dictionary.yaml) and the document types / statuses (backend/app/domain/models.py).
"""

from __future__ import annotations

import csv
import itertools
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

import yaml
from app.domain.models import DocStatus, DocType
from app.domain.text import fold, stem

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
CYR = re.compile(r"[а-яё]", re.IGNORECASE)
LAT = re.compile(r"[a-z]", re.IGNORECASE)

# Russian words for types and statuses as the UI and the corpus write them (frontend/src/lib/labels.ts + the tags).
TYPE_WORDS: dict[str, set[str]] = {
    "overview": {"overview", "обзор", "продукт"},
    "architecture": {"architecture", "архитектура"},
    "source": {"source", "sources", "источник", "источники", "система-источник"},
    "domain": {"domain", "домен"},
    "dataset": {"dataset", "датасет", "набор-данных"},
    "integration": {"integration", "интеграция"},
    "process": {"process", "processes", "процесс", "процессы"},
    "decision": {"decision", "решение", "adr"},
    "standard": {"standard", "стандарт"},
    "guide": {"guide", "руководство", "how-to"},
    "glossary": {"glossary", "глоссарий"},
}
STATUS_WORDS: dict[str, set[str]] = {
    "draft": {"draft", "черновик"},
    "in_review": {"in-review", "review", "ревью", "на-рассмотрении"},
    "approved": {"approved", "утверждено", "утверждён", "утвержден"},
    "deprecated": {"deprecated", "устарел", "устаревший", "legacy"},
}
# Words that describe the corpus or the product rather than the subject of one document.
CORPUS_WORDS = {"demo", "демо", "synthetic", "синтетические-данные", "english", "m10", "sqlite", "fts"}


def script(tag: str) -> str:
    cyr, lat = bool(CYR.search(tag)), bool(LAT.search(tag))
    return "mixed" if cyr and lat else "ru" if cyr else "en" if lat else "other"


_TRANSLIT = dict(
    zip(
        "абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
        ["a", "b", "v", "g", "d", "e", "e", "zh", "z", "i", "i", "k", "l", "m", "n", "o", "p", "r", "s", "t", "u",
         "f", "kh", "ts", "ch", "sh", "sch", "", "y", "", "e", "yu", "ya"],
        strict=True,
    )
)


def _similarity(a: str, b: str) -> float:
    """1 − normalised Levenshtein distance."""
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return 1 - prev[-1] / max(len(a), len(b), 1)


def sounds_alike(en: str, ru: str) -> bool:
    """A loan word written in Cyrillic («аудит» / audit, «карантин» / quarantine): compare the transliteration."""
    latin = "".join(_TRANSLIT.get(ch, ch) for ch in fold(ru)).replace("-", "")
    return _similarity(latin, fold(en).replace("-", "").replace("_", "")) >= 0.6


def key(tag: str) -> str:
    """The comparison key of a tag: folded, `_` → `-`, each word stemmed (`processes` ~ `process`, `сборки` ~ `сборка`)."""
    return "-".join(stem(part) for part in fold(tag).replace("_", "-").split("-") if part)


def main() -> None:
    snap = json.loads((HERE / "tags_snapshot.json").read_text(encoding="utf-8"))
    docs = snap["documents"]
    entities = snap["entities"]
    n_docs = len(docs)
    freq = Counter(t for d in docs for t in d["tags"])
    docs_of: dict[str, set[str]] = defaultdict(set)
    for d in docs:
        for t in d["tags"]:
            docs_of[t].add(d["id"])

    # 1. Variants of one spelling: same key after folding, `_`/`-` and stemming (plural/singular, case forms).
    by_key: dict[str, list[str]] = defaultdict(list)
    for t in sorted(freq):
        by_key[key(t)].append(t)
    variants = {k: v for k, v in by_key.items() if len(v) > 1}

    # 2. RU ↔ EN pairs: the corpus writes a translation NEXT to its original; adjacent tags of different scripts on
    #    one document are a candidate pair, confirmed by the number of documents and by the search dictionary.
    adjacent: Counter[tuple[str, str]] = Counter()
    for d in docs:
        tags = d["tags"]
        for a, b in itertools.pairwise(tags):
            sa, sb = script(a), script(b)
            if {sa, sb} == {"en", "ru"}:
                en, ru = (a, b) if sa == "en" else (b, a)
                adjacent[(en, ru)] += 1
    dictionary = yaml.safe_load((ROOT / "backend/app/search_dictionary/dictionary.yaml").read_text(encoding="utf-8"))
    group_of: dict[str, str] = {}
    for g in dictionary.get("groups", []):
        for term in g["terms"]:
            group_of[key(term.replace(" ", "-"))] = g["id"]
    abbr_meanings: dict[str, list[str]] = {}
    ambiguous_abbr: dict[str, list[str]] = {}
    for a in dictionary.get("abbreviations", []):
        abbr_meanings[fold(a["abbr"])] = a["meanings"]
        if a.get("ambiguous_with"):
            ambiguous_abbr[fold(a["abbr"])] = a["ambiguous_with"]
    def same_group(en: str, ru: str) -> bool:
        return group_of.get(key(en)) is not None and group_of.get(key(en)) == group_of.get(key(ru))

    def weight(a: str, b: str) -> int:
        en, ru = (a, b) if script(a) == "en" else (b, a)
        return adjacent[(en, ru)] + (5 if same_group(en, ru) else 0) + (2 if sounds_alike(en, ru) else 0)

    # Adjacency alone also pairs the RU half of one pair with the EN half of the next («catalog, каталог,
    # integration, …» → «каталог/integration»). So each document is split into NON-overlapping adjacent pairs with
    # the largest total corpus weight (a small dynamic programme), and a pair is kept only when its two tags are each
    # other's most frequent chosen partner.
    chosen: Counter[tuple[str, str]] = Counter()
    for d in docs:
        tags = d["tags"]
        best: list[tuple[int, list[tuple[str, str]]]] = [(0, [])] * (len(tags) + 1)
        for i in range(len(tags) - 1, -1, -1):
            options = [best[i + 1]]
            if i + 1 < len(tags) and {script(tags[i]), script(tags[i + 1])} == {"en", "ru"}:
                w = weight(tags[i], tags[i + 1])
                options.append((w + best[i + 2][0], [(tags[i], tags[i + 1]), *best[i + 2][1]]))
            best[i] = max(options, key=lambda o: o[0])
        for a, b in best[0][1]:
            chosen[(a, b) if script(a) == "en" else (b, a)] += 1
    top_en: dict[str, tuple[str, int]] = {}
    top_ru: dict[str, tuple[str, int]] = {}
    for (en, ru), n in sorted(chosen.items(), key=lambda x: (-x[1], x[0])):
        top_en.setdefault(en, (ru, n))
        top_ru.setdefault(ru, (en, n))
    pairs = []
    for (en, ru), n in sorted(chosen.items(), key=lambda x: (-x[1], x[0])):
        if top_en[en][0] == ru and top_ru[ru][0] == en:
            alike, grouped = sounds_alike(en, ru), same_group(en, ru)
            # «confirmed»: seen on ≥ 2 documents, or backed by the dictionary or by the spelling; a single adjacency
            # without either is only a candidate for a person to confirm.
            confidence = "confirmed" if n >= 2 or grouped or alike else "candidate"
            pairs.append(
                {"en": en, "ru": ru, "documents": n, "dictionary": grouped, "alike": alike, "confidence": confidence}
            )
    confirmed = [p for p in pairs if p["confidence"] == "confirmed"]
    paired = {p["en"] for p in confirmed} | {p["ru"] for p in confirmed}
    unpaired_ru = sorted(t for t in freq if script(t) == "ru" and t not in paired)
    unpaired_en = sorted(t for t in freq if script(t) == "en" and t not in paired)

    # 3. Synonyms beyond translation: tags in one dictionary group, and tags that are an abbreviation of another tag.
    synonym_groups: dict[str, set[str]] = defaultdict(set)
    for t in freq:
        g = group_of.get(key(t))
        if g:
            synonym_groups[g].add(t)
    for abbr, meanings in abbr_meanings.items():
        if abbr in freq:
            for m in meanings:
                for t in freq:
                    if key(t) == key(m.replace(" ", "-")):
                        synonym_groups[f"abbr:{abbr}"].update({abbr, t})
    synonym_groups = {g: ts for g, ts in synonym_groups.items() if len(ts) > 1}

    # 4. Ambiguous: an abbreviation the dictionary marks as ambiguous, or a tag that is also an application term with
    #    another meaning (the product's «Актуальность» vs the data property «freshness»; «review» as a status).
    ambiguous = {abbr: f"словарь поиска: также «{', '.join(w)}»" for abbr, w in ambiguous_abbr.items() if abbr in freq}
    product_terms = {
        "freshness": "свойство данных (задержка) и одноимённая функция приложения «Плановая проверка» (M12-G1)",
        "актуальность": "свойство данных и функция приложения «Актуальность» (оценка аналитика)",
        "review": "процесс ревью и статус документа «На рассмотрении»",
        "ревью": "процесс ревью и статус документа «На рассмотрении»",
        "source": "система-источник (тип `source`) и источник цитаты",
        "источник": "система-источник (тип `source`) и источник цитаты",
        "model": "логическая / физическая модель данных и AI-модель",
        "модель": "логическая / физическая модель данных и AI-модель",
        "profile": "профиль системы-источника и профиль данных",
        "профиль": "профиль системы-источника и профиль данных",
    }
    for t, why in product_terms.items():
        if t in freq:
            ambiguous[t] = why

    # 5. Overlaps with document types and statuses (a tag that repeats a field the document already has).
    type_overlap: dict[str, dict[str, int]] = {}
    for t in freq:
        for ty, words in TYPE_WORDS.items():
            if fold(t) in words:
                same = sum(1 for d in docs if t in d["tags"] and d["type"] == ty)
                type_overlap[t] = {"type": ty, "docs": freq[t], "docs_of_that_type": same}  # type: ignore[dict-item]
    status_overlap = {}
    for t in freq:
        for st, words in STATUS_WORDS.items():
            if fold(t) in words:
                same = sum(1 for d in docs if t in d["tags"] and d["status"] == st)
                status_overlap[t] = {"status": st, "docs": freq[t], "docs_with_that_status": same}

    # 6. Overlaps with graph entities: a tag equal to an entity key, name or alias (or `sys-<x>` for key SYS-<X>).
    entity_overlap: dict[str, list[str]] = defaultdict(list)
    for e in entities:
        names = {key(e["key"]), key(e["name"].replace(" ", "-"))} | {key(a.replace(" ", "-")) for a in e["aliases"]}
        for t in freq:
            if key(t) in names:
                entity_overlap[t].append(e["id"])

    # 7. Too general / too specific.
    general = {t: n for t, n in freq.items() if n / n_docs >= 0.10}
    corpus = sorted(t for t in freq if fold(t) in CORPUS_WORDS)
    physical = sorted(t for t in freq if "_" in t or re.fullmatch(r"[a-z]+[a-z0-9]*table|sl-.*|map-.*", fold(t)))
    singletons = sorted(t for t, n in freq.items() if n == 1)

    # 8. Potential subject areas: concepts (an EN tag with its RU partner) that co-occur, without type / status /
    #    corpus / general tags; deterministic label propagation over the co-occurrence graph.
    concept: dict[str, str] = {}
    for p in confirmed:
        concept.setdefault(p["en"], p["en"])
        concept.setdefault(p["ru"], concept[p["en"]])
    excluded = set(type_overlap) | set(status_overlap) | set(corpus) | set(general)

    def concept_of(t: str) -> str:
        return concept.get(t, t)

    co: Counter[tuple[str, str]] = Counter()
    concept_docs: dict[str, set[str]] = defaultdict(set)
    for d in docs:
        cs = sorted({concept_of(t) for t in d["tags"] if t not in excluded})
        for c in cs:
            concept_docs[c].add(d["id"])
        for i, a in enumerate(cs):
            for b in cs[i + 1 :]:
                co[(a, b)] += 1
    nodes = sorted(c for c, ds in concept_docs.items() if len(ds) >= 2)
    neigh: dict[str, Counter[str]] = defaultdict(Counter)
    for (a, b), w in co.items():
        if a in concept_docs and b in concept_docs and len(concept_docs[a]) >= 2 and len(concept_docs[b]) >= 2:
            neigh[a][b] += w
            neigh[b][a] += w
    label = {c: c for c in nodes}
    for _ in range(20):
        changed = False
        for c in nodes:
            if not neigh[c]:
                continue
            score: Counter[str] = Counter()
            for nb, w in neigh[c].items():
                score[label[nb]] += w
            best = min(score.items(), key=lambda x: (-x[1], x[0]))[0]
            if best != label[c]:
                label[c], changed = best, True
        if not changed:
            break
    clusters: dict[str, list[str]] = defaultdict(list)
    for c in nodes:
        clusters[label[c]].append(c)
    folder_of = {d["id"]: (d["path"].split("/")[1] if d["path"].count("/") > 1 else "(корень)") for d in docs}
    areas = []
    for members in sorted(clusters.values(), key=lambda m: (-len(m), m)):
        if len(members) < 3:
            continue
        ds = set().union(*(concept_docs[m] for m in members))
        folders = Counter(folder_of[x] for x in ds)
        top = sorted(folders.items(), key=lambda x: (-x[1], x[0]))[:3]  # ties by name: a stable report
        areas.append({"concepts": sorted(members), "documents": len(ds), "folders": top})

    results = {
        "documents": n_docs,
        "distinct_tags": len(freq),
        "assignments": sum(freq.values()),
        "singletons": len(singletons),
        "tags_per_document": Counter(len(d["tags"]) for d in docs).most_common(),
        "by_script": Counter(script(t) for t in freq).most_common(),
        "ru_en_pairs": pairs,
        "concepts_after_pairing": len({concept_of(t) for t in freq}),
        "unpaired_ru": unpaired_ru,
        "unpaired_en_count": len(unpaired_en),
        "spelling_variants": variants,
        "synonym_groups": {g: sorted(ts) for g, ts in sorted(synonym_groups.items())},
        "ambiguous": ambiguous,
        "type_overlap": type_overlap,
        "status_overlap": status_overlap,
        "entity_overlap": dict(entity_overlap),
        "general": dict(sorted(general.items(), key=lambda x: -x[1])),
        "corpus_tags": corpus,
        "physical_names": physical,
        "potential_subject_areas": areas,
        "top_tags": freq.most_common(30),
    }
    (HERE / "tag_study_results.json").write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")

    # The alias PROPOSAL: one row per surface form → a canonical key (English kebab-case of the concept) and why.
    rows = []
    for t in sorted(freq):
        canonical = concept_of(t)
        reasons = []
        if canonical != t:
            reasons.append("ru-en")
        k = key(t)
        if k in variants and variants[k][0] != t:
            canonical = concept_of(variants[k][0])
            reasons.append("variant")
        if t in type_overlap:
            reasons.append(f"type:{type_overlap[t]['type']}")
        if t in status_overlap:
            reasons.append(f"status:{status_overlap[t]['status']}")
        if t in entity_overlap:
            reasons.append("entity:" + "|".join(entity_overlap[t]))
        if t in ambiguous:
            reasons.append("ambiguous")
        if t in corpus:
            reasons.append("corpus")
        if t in physical:
            reasons.append("physical-name")
        rows.append({"tag": t, "documents": freq[t], "canonical_candidate": canonical, "reasons": ";".join(reasons)})
    with (HERE / "tag_aliases_proposal.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["tag", "documents", "canonical_candidate", "reasons"], lineterminator="\n")
        w.writeheader()
        w.writerows(rows)

    print(f"documents {n_docs}, distinct tags {len(freq)}, assignments {sum(freq.values())}, singletons {len(singletons)}")
    print(f"ru-en pairs: confirmed {len(confirmed)}, candidates {len(pairs) - len(confirmed)}")
    print(f"concepts after merging confirmed pairs {results['concepts_after_pairing']}")
    print(f"unpaired ru {len(unpaired_ru)}, unpaired en {len(unpaired_en)}")
    print(f"spelling variant groups {len(variants)}, synonym groups {len(synonym_groups)}, ambiguous {len(ambiguous)}")
    print(f"type overlap {len(type_overlap)}, status overlap {len(status_overlap)}, entity overlap {len(entity_overlap)}")
    print(f"general (>=10% docs) {len(general)}, corpus {len(corpus)}, physical names {len(physical)}")
    print(f"potential subject areas {len(areas)}")
    assert {t.value for t in DocType} == set(TYPE_WORDS), "TYPE_WORDS must cover every DocType"
    assert {s.value for s in DocStatus} == set(STATUS_WORDS), "STATUS_WORDS must cover every DocStatus"


if __name__ == "__main__":
    main()
