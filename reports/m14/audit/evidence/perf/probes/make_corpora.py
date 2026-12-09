"""Synthetic corpora for the perf audit (scratch only). Each corpus = fixtures/knowledge + bench stress docs + extras."""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from common import AUDIT, S, bench_module

sys.path.insert(0, str(AUDIT / "backend"))
mb = bench_module()
TARGETS = ["DEMO-PROC-001", "DEMO-PROC-002", "DEMO-PROC-003", "DEMO-PROC-004", "DEMO-PROC-005", "DEMO-PROC-006",
           "DEMO-PROC-007", "DEMO-PROC-008", "DEMO-PROC-010", "DEMO-SEM-001", "DEMO-SEM-002", "DEMO-SEM-003"]


def large(doc_id: str, size: int, extra_front: str = "", mention_targets: bool = True) -> str:
    text = mb.large_document(size)
    text = text.replace(mb.LARGE_DOC, doc_id)
    if not mention_targets:  # no [[...]] / ids of other documents in the body
        text = text.replace("см. [[DEMO-BENCH-HUB-", "см. раздел HUBX-").replace("[[DEMO-BENCH-CYC-1]]", "пункт без ссылки")
    if extra_front:
        text = text.replace("tags: [bench, нагрузка]\n", "tags: [bench, нагрузка]\n" + extra_front, 1)
    return text


def stress2(dest: Path, large_kb: int = 500) -> None:
    """bench corpus + 6 large documents L1..L6 + one large document with 12 typed relations it never mentions."""
    if dest.exists():
        return
    mb.stress_corpus(AUDIT / "fixtures" / "knowledge", dest)
    folder = dest / "bench2"
    folder.mkdir()
    for k in range(1, 7):
        (folder / f"DEMO-BENCH-L{k}.md").write_text(large(f"DEMO-BENCH-L{k}", large_kb * 1024), encoding="utf-8")
    rel = "relations:\n  depends_on: [" + ", ".join(TARGETS) + "]\n"
    (folder / "DEMO-BENCH-GL.md").write_text(
        large("DEMO-BENCH-GL", large_kb * 1024 - 20 * 1024, rel, mention_targets=False), encoding="utf-8")


def hub_multi(dest: Path, integrations: int) -> None:
    """m14_bench hub, but every document of 48 integrations ALSO declares the hub and the catalog (50 entities,
    96 relations per document: inside the per-document limits)."""
    if dest.exists():
        return
    shutil.copytree(AUDIT / "fixtures" / "knowledge", dest)
    folder = dest / "hubmulti"
    folder.mkdir()
    per = 48
    for n in range(integrations // per):
        doc_id = f"DEMO-HM-{n:05d}"
        ents = [f"  - key: {mb.HUB}\n    kind: system\n    name: Хаб нагрузки\n",
                "  - key: SYS-HMCAT\n    kind: system\n    name: Каталог нагрузки\n"]
        rels = []
        for i in range(per):
            key = f"INT-HM-{n:05d}-{i:02d}"
            ents.append(f"  - key: {key}\n    kind: integration\n    name: Поток {n:05d}-{i:02d}\n")
            rels.append(f"  - subject: {key}\n    predicate: reads_from\n    object: {mb.HUB}\n")
            rels.append(f"  - subject: {key}\n    predicate: writes_to\n    object: SYS-HMCAT\n")
        extra = "entities:\n" + "".join(ents) + "entity_relations:\n" + "".join(rels)
        body = f"## Назначение\n\nСинтетический документ нагрузки {n:05d}: потоки читают данные из {mb.HUB}.\n"
        (folder / f"{doc_id}.md").write_text(mb._front(doc_id, f"Потоки HM {n:05d}", "integration", extra) + body,
                                             encoding="utf-8")


if __name__ == "__main__":
    what = sys.argv[1]
    if what == "stress2":
        kb = int(sys.argv[2]) if len(sys.argv) > 2 else 500
        stress2(S / "corpus" / f"stress2_{kb}", kb)
    elif what == "hubmulti":
        hub_multi(S / "corpus" / f"hubmulti_{sys.argv[2]}", int(sys.argv[2]))
    print("ok")
