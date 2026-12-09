"""Tiny SYNTHETIC corpus + helpers for the auditor's negative examples (fed straight into m14_eval functions)."""
from __future__ import annotations
import tempfile
from pathlib import Path
from typing import Any
from app.evaluation import m14_eval as ev

DOCS = {
    "T-INT-001": """---
id: T-INT-001
title: "Интеграция A"
status: approved
synthetic: true
relations:
  depends_on: [T-SYS-001]
entity_relations:
  - {subject: INT-A, predicate: reads_from, object: SYS-S}
  - {subject: INT-A, predicate: writes_to, object: SYS-T}
---
Синтетический демо-документ: описывает вымышленную учебную модель.
Интеграция A выполняет не более 5 повторных попыток при недоступности источника.
""",
    "T-INT-003": """---
id: T-INT-003
title: "Политика повторов"
status: approved
synthetic: true
---
Интеграция A выполняет не более 5 повторных попыток при недоступности источника.
""",
    "T-INT-002": """---
id: T-INT-002
title: "Черновик B"
status: draft
synthetic: true
relations:
  depends_on: [T-SYS-002]
entity_relations:
  - {subject: INT-B, predicate: reads_from, object: SYS-S}
  - {subject: INT-B, predicate: writes_to, object: SYS-U}
---
Черновик: интеграция B читает из S и пишет в U.
""",
    "T-SYS-001": "---\nid: T-SYS-001\ntitle: \"Система S\"\nstatus: approved\nsynthetic: true\n---\nСистема S.\n",
    "T-SYS-002": "---\nid: T-SYS-002\ntitle: \"Система T\"\nstatus: approved\nsynthetic: true\n---\nСистема T.\n",
    "T-SEC-009": """---
id: T-SEC-009
title: "Скрытый профиль"
status: approved
synthetic: true
relations:
  depends_on: [T-SYS-002]
---
Скрытый профиль зависит от системы T.
""",
}

def corpus() -> ev.Corpus:
    tmp = Path(tempfile.mkdtemp(prefix="m14audit-mini-"))
    for doc, text in DOCS.items():
        (tmp / f"{doc}.md").write_text(text, encoding="utf-8")
    return ev.Corpus.load(tmp)

def row(case: dict[str, Any], cfg: str = "X") -> ev.CaseRow:
    return ev.CaseRow(config=cfg, split="probe", case_id=str(case["id"]), group="g", language="ru", skill="s",
                      answerable=bool(case.get("answerable", True)))

def score(case: dict[str, Any], response: dict[str, Any], c: ev.Corpus) -> ev.CaseRow:
    return ev.score_case(row(case), case, response, c)

def cite(doc: str, excerpt: str) -> dict[str, Any]:
    return {"document_id": doc, "excerpt": excerpt}

def link(src: str, rel: str, dst: str, graph: str = "entity", **kw: Any) -> dict[str, Any]:
    return {"source": src, "relation": rel, "target": dst, "graph": graph, **kw}

def show(label: str, value: Any) -> None:
    print(f"{label}: {value}")
