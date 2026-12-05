"""M12-G4 independent audit — differential Python (backend/app/domain/structured_table.py + markdown-it fences) vs TS
(frontend/src/lib/structuredTable.ts, bundled with the tree's own esbuild into tests/g4/node/structuredTable.cjs and run
by node/diff.cjs) on a bounded, seeded set of mutated examples (A-G4-05, A-G4-06, A-G4-09, A-G4-04 lib part).
Pure functions only; node runs locally, no network."""

from __future__ import annotations

import copy
import json
import random
import subprocess
from pathlib import Path
from typing import Any

import pytest

from app.domain.markdown import _PARSER
from app.domain.structured_table import (
    StructuredTableError,
    TableOperationError,
    is_structured_info,
    merge,
    parse_table,
    serialize,
    unmerge,
)

HERE = Path(__file__).resolve().parent
NODE_DIR = HERE / "node"

SEEDS: list[dict[str, Any]] = [
    {"schema": "skh-table/1", "rows": 3, "columns": 3, "cells": [
        {"id": "m1", "r": 0, "c": 0, "rowspan": 1, "colspan": 2, "header": True, "text": "Сводка выгрузки",
         "merged_from": [{"id": "h1", "r": 0, "c": 0, "rowspan": 1, "colspan": 1, "header": True, "text": "Сводка"},
                         {"id": "h2", "r": 0, "c": 1, "rowspan": 1, "colspan": 1, "header": True, "text": "выгрузки"}]},
        {"id": "h3", "r": 0, "c": 2, "rowspan": 1, "colspan": 1, "header": True, "align": "right", "text": "Итог"},
        {"id": "a", "r": 1, "c": 0, "rowspan": 2, "colspan": 1, "text": "Модуль **A** 😀"},
        {"id": "b", "r": 1, "c": 1, "rowspan": 1, "colspan": 1, "text": "Частота \\ \"кавычки\""},
        {"id": "c", "r": 1, "c": 2, "rowspan": 1, "colspan": 1, "align": "center", "text": "`код`"},
        {"id": "d", "r": 2, "c": 1, "rowspan": 1, "colspan": 2, "text": ""}]},
    {"schema": "skh-table/1", "rows": 2, "columns": 2, "cells": [
        {"id": "x", "r": 0, "c": 0, "rowspan": 2, "colspan": 2, "text": "Всё",
         "merged_from": [{"id": "o1", "r": 0, "c": 0, "rowspan": 1, "colspan": 1, "text": "Вс"},
                         {"id": "o2", "r": 0, "c": 1, "rowspan": 2, "colspan": 1, "text": "ё"},
                         {"id": "o3", "r": 1, "c": 0, "rowspan": 1, "colspan": 1, "text": ""}]}]},
    {"schema": "skh-table/1", "rows": 1, "columns": 1, "cells": [
        {"id": "z", "r": 0, "c": 0, "rowspan": 1, "colspan": 1, "text": "ok line"}]},
]


def _py_parse(src: str) -> dict[str, Any]:
    try:
        t = parse_table(src)
    except StructuredTableError as exc:
        return {"ok": False, "code": exc.code}
    return {"ok": True, "canonical": serialize(t)}


INT_VALUES: list[Any] = [0, -1, 1, 2, 3, 19, 20, 21, 199, 200, 201, 2000, 10**20, True, None, "1", [], {}]


def _mutations(rng: random.Random) -> list[str]:
    out: list[str] = []
    for seed in SEEDS:
        out.append(json.dumps(seed, ensure_ascii=False))
        out.append(json.dumps(seed, ensure_ascii=True, indent=2))
        for _ in range(140):
            t = copy.deepcopy(seed)
            cells = t["cells"]
            cell = rng.choice(cells)
            target = rng.choice([t, cell, *(cell.get("merged_from") or [])])
            kind = rng.randrange(14)
            if kind == 0:
                key = rng.choice(["rows", "columns"]) if target is t else rng.choice(["r", "c", "rowspan", "colspan"])
                target[key] = rng.choice(INT_VALUES)
            elif kind == 1:
                keys = [k for k in target if k != "merged_from"]
                del target[rng.choice(keys)]
            elif kind == 2:
                target[rng.choice(["extra", "Merged_from", "__proto__", "constructor", "merged_from", "zz", "а"])] = 1
            elif kind == 3:
                cell["id"] = rng.choice([c["id"] for c in cells] + ["bad id", "", "a" * 33, "-x", "ок", "\ud800"])
            elif kind == 4:
                cell["text"] = rng.choice(["a" * 1000, "a" * 1001, "😀" * 1000, "😀" * 1001, "x\ty", "x\ny", "x\x7fy",
                                           "x\ud800y", "x\udfffy", "\u0085", " ", 5, None])
            elif kind == 5:
                cell["header"] = rng.choice(["true", 1, None, False, True])
            elif kind == 6:
                cell["align"] = rng.choice(["LEFT", None, "", "justify", 1, "left"])
            elif kind == 7:
                mf = cell.get("merged_from")
                choice = rng.randrange(6)
                if choice == 0:
                    cell["merged_from"] = [] if rng.random() < 0.5 else "x"
                elif choice == 1 and mf:
                    mf[0]["merged_from"] = copy.deepcopy(mf)
                elif choice == 2 and mf:
                    mf.pop()
                elif choice == 3 and mf:
                    mf[0]["r"] = t["rows"] - 1
                    mf[0]["c"] = t["columns"] - 1
                elif choice == 4 and mf:
                    mf.append(copy.deepcopy(mf[0]))
                    mf[-1]["id"] = "dupe"
                else:
                    cell["merged_from"] = [{"id": "q1", "r": cell["r"], "c": cell["c"], "rowspan": 1, "colspan": 1,
                                            "text": ""}, {"id": "q2", "r": cell["r"], "c": cell["c"], "rowspan": 1,
                                                          "colspan": 1, "text": ""}]
            elif kind == 8:
                cells.remove(cell) if len(cells) > 1 else cells.clear()
            elif kind == 9:
                cells.append(copy.deepcopy(cell) | {"id": "ovl"})
            elif kind == 10:
                t["cells"] = rng.choice([[], {}, "x", None, [1], [[]]])
            elif kind == 11:
                t["schema"] = rng.choice(["skh-table/2", "SKH-TABLE/1", 1, None, "skh-table/1 "])
            elif kind == 12:
                t["rows"], t["columns"] = rng.choice([(200, 10), (100, 20), (201, 1), (1, 21), (2000, 1), (50, 41)])
            else:
                rng.shuffle(cells)
                for c in cells:
                    items = list(c.items())
                    rng.shuffle(items)
                    c.clear()
                    c.update(items)
            out.append(json.dumps(t, ensure_ascii=rng.random() < 0.5))
    base = json.dumps(SEEDS[2], ensure_ascii=False, separators=(",", ":"))
    assert '"rows":1' in base and '"r":0' in base and '"text"' in base
    raw = [
        "﻿" + base, base + "﻿", " \t\r\n" + base + "\n\n", " " + base,
        base.replace('"rows":1', '"rows":NaN'), base.replace('"rows":1', '"rows":Infinity'),
        base.replace('"rows":1', '"rows":-Infinity'), base.replace('"rows":1', '"rows":1e0'),
        base.replace('"rows":1', '"rows":1E+0'), base.replace('"rows":1', '"rows":1.0'),
        base.replace('"rows":1', '"rows":-0'), base.replace('"r":0', '"r":-0'),
        base.replace('"rows":1', '"rows":1' + "0" * 400),
        base.replace('"rows":1', '"rows":1' + "0" * 4400),
        base.replace('"rows":1', '"rows":9007199254740993'),
        base.replace('"rows":1', '"rows":01'), base.replace('"rows":1', '"rows":+1'),
        base.replace('"rows":1', '"rows":1,"rows":1'), base.replace('"rows":1', '"rows":1,"r\\u006fws":1'),
        base.replace('"schema"', '"sch\\u0065ma"'), base.replace('"text"', '"t\\u0065xt"'),
        base.replace("]}", "],}"), base + ",", base.replace('"', "'"), "/*c*/" + base, base + "//c",
        "[" * 8 + "]" * 8, "[" * 9 + "]" * 9, '{"s":"' + "[" * 50 + '"}', "{" * 9, "]" * 20 + "[" * 20,
        '"\\' + '"' + "[" * 20, "", " ", "null", "1", '"x"', "[]", "{}", "true",
        '{"schema":"skh-table/1","rows":1,"columns":1,"cells":[{"id":"a","r":0,"c":0,"rowspan":1,"colspan":1,'
        '"text":"\\ud83d\\ude00"}]}',
        '{"schema":"skh-table/1","rows":1,"columns":1,"cells":[{"id":"a","r":0,"c":0,"rowspan":1,"colspan":1,'
        '"text":"\\ude00\\ud83d"}]}',
        '{"schema":"skh-table/1","rows":1,"columns":1,"cells":[{"id":"a","r":0,"c":0,"rowspan":1,"colspan":1,'
        '"text":"\\u0000"}]}',
        '{"schema":"skh-table/1","rows":1,"columns":1,"cells":[{"id":"a","r":0,"c":0,"rowspan":1,"colspan":1,'
        '"text":"' + "я" * 22000 + '"}]}',
        '{"schema":"skh-table/1","rows":1,"columns":1,"cells":[{"id":"a","r":0,"c":0,"rowspan":1,"colspan":1,'
        '"text":"' + "x" * 70000 + '"}]}',
        '{"' + "k" * 2000 + '":1,"schema":"skh-table/1"}',
    ]
    return out + raw


def _t(rows: int, cols: int, cells: list[dict[str, Any]]) -> str:
    return json.dumps({"schema": "skh-table/1", "rows": rows, "columns": cols, "cells": cells}, ensure_ascii=False)


def _c(i: str, r: int, c: int, rs: int = 1, cs: int = 1, text: str = "x", **kw: Any) -> dict[str, Any]:
    return {"id": i, "r": r, "c": c, "rowspan": rs, "colspan": cs, "text": text, **kw}


_ORIG2 = [_c("o1", 0, 0), _c("o2", 0, 1)]
EXPLICIT: list[tuple[str, str, str]] = [
    ("span_0", _t(1, 1, [_c("a", 0, 0, 0, 1)]), "span"),
    ("span_neg", _t(1, 1, [_c("a", 0, 0, 1, -1)]), "span"),
    ("span_21", _t(21, 1, [_c("a", 0, 0, 21, 1)]), "span"),
    ("span_float", _t(1, 1, [_c("a", 0, 0)]).replace('"rowspan": 1', '"rowspan": 1.5'), "json"),
    ("overlap", _t(1, 2, [_c("a", 0, 0, 1, 2), _c("b", 0, 1)]), "overlap"),
    ("gap", _t(1, 2, [_c("a", 0, 0)]), "hole"),
    ("unequal_rows", _t(2, 2, [_c("a", 0, 0), _c("b", 0, 1), _c("c", 1, 0)]), "hole"),
    ("grid_201x10", _t(201, 10, [_c("a", 0, 0)]), "size"),
    ("grid_100x21", _t(100, 21, [_c("a", 0, 0)]), "size"),
    ("grid_101x20", _t(101, 20, [_c("a", 0, 0)]), "size"),
    ("grid_2000_ok", _t(100, 20, [_c(f"r{r}", r, 0, 1, 20) for r in range(100)]), "OK"),
    ("too_many_cells", _t(1, 1, [_c("a", 0, 0), _c("b", 0, 0)]), "cells"),
    ("text_1001", _t(1, 1, [_c("a", 0, 0, text="я" * 1001)]), "text"),
    ("text_1000_astral", _t(1, 1, [_c("a", 0, 0, text="😀" * 1000)]), "OK"),
    ("text_nl", _t(1, 1, [_c("a", 0, 0, text="a\nb")]), "text"),
    ("text_surrogate", _t(1, 1, [_c("a", 0, 0, text="\ud800")]), "text"),
    ("mf_single", _t(1, 2, [_c("m", 0, 0, 1, 2, merged_from=[_c("o1", 0, 0)])]), "merged_from"),
    ("mf_gap", _t(1, 3, [_c("m", 0, 0, 1, 3, merged_from=_ORIG2)]), "merged_from"),
    ("mf_outside", _t(1, 3, [_c("m", 0, 0, 1, 2, merged_from=[_c("o1", 0, 0), _c("o2", 0, 2)]), _c("z", 0, 2)]),
     "merged_from"),
    ("mf_overlap", _t(1, 2, [_c("m", 0, 0, 1, 2, merged_from=[_c("o1", 0, 0, 1, 2), _c("o2", 0, 1)])]), "merged_from"),
    ("mf_nested", _t(1, 2, [_c("m", 0, 0, 1, 2, merged_from=[_c("o1", 0, 0, merged_from=_ORIG2), _c("o2", 0, 1)])]),
     "merged_from"),
    ("mf_dup_id", _t(1, 2, [_c("m", 0, 0, 1, 2, merged_from=[_c("m", 0, 0), _c("o2", 0, 1)])]), "duplicate_id"),
    ("nest_10k", "[" * 10_000 + "]" * 10_000, "json"),
    ("too_large", '{"x":"' + "я" * 40_000 + '"}', "too_large"),
    ("bom", "﻿" + _t(1, 1, [_c("a", 0, 0)]), "json"),
    ("nan", _t(1, 1, [_c("a", 0, 0)]).replace('"rows": 1', '"rows": NaN'), "json"),
    ("inf", _t(1, 1, [_c("a", 0, 0)]).replace('"rows": 1', '"rows": Infinity'), "json"),
    ("ninf", _t(1, 1, [_c("a", 0, 0)]).replace('"rows": 1', '"rows": -Infinity'), "json"),
    ("dup_key", _t(1, 1, [_c("a", 0, 0)]).replace('"rows": 1', '"rows": 1, "rows": 1'), "json"),
    ("bigint_20", _t(1, 1, [_c("a", 0, 0)]).replace('"rows": 1', '"rows": 100000000000000000000'), "size"),
    ("bigint_4400", _t(1, 1, [_c("a", 0, 0)]).replace('"rows": 1', '"rows": 1' + "0" * 4400), "json"),
]


def _ops(rng: random.Random) -> list[dict[str, Any]]:
    ops: list[dict[str, Any]] = []
    for seed in SEEDS[:2]:
        src = json.dumps(seed, ensure_ascii=False)
        table = parse_table(src)
        ids = [c.id for c in table.cells] + [o.id for c in table.cells for o in c.merged_from]
        for _ in range(60):
            k = rng.randint(1, 4)
            ops.append({"kind": "merge", "source": src, "ids": [rng.choice(ids + ["nope"]) for _ in range(k)]})
        for c in table.cells:
            for keep in (False, True):
                ops.append({"kind": "unmerge", "source": src, "id": c.id, "keep": keep})
    # a grid of 1x1 cells: every rectangle
    g = {"schema": "skh-table/1", "rows": 4, "columns": 4, "cells": [
        {"id": f"g{r}{c}", "r": r, "c": c, "rowspan": 1, "colspan": 1, "header": r == 0, "text": f"т{r}{c}"}
        for r in range(4) for c in range(4)]}
    src = json.dumps(g, ensure_ascii=False)
    for _ in range(80):
        ids = rng.sample([f"g{r}{c}" for r in range(4) for c in range(4)], rng.randint(2, 6))
        ops.append({"kind": "merge", "source": src, "ids": ids})
    big = {"schema": "skh-table/1", "rows": 1, "columns": 2, "cells": [
        {"id": "p", "r": 0, "c": 0, "rowspan": 1, "colspan": 1, "text": "ж" * 1000},
        {"id": "q", "r": 0, "c": 1, "rowspan": 1, "colspan": 1, "text": "ж" * 10}]}
    ops.append({"kind": "merge", "source": json.dumps(big, ensure_ascii=False), "ids": ["p", "q"]})
    wide = {"schema": "skh-table/1", "rows": 1, "columns": 20, "cells": [
        {"id": "w0", "r": 0, "c": 0, "rowspan": 1, "colspan": 19, "text": "a"},
        {"id": "w1", "r": 0, "c": 19, "rowspan": 1, "colspan": 1, "text": "b"}]}
    ops.append({"kind": "merge", "source": json.dumps(wide), "ids": ["w0", "w1"]})
    return ops


def _py_op(op: dict[str, Any]) -> dict[str, Any]:
    table = parse_table(op["source"])
    try:
        if op["kind"] == "merge":
            result = merge(table, op["ids"])
        else:
            result = unmerge(table, op["id"], keep_text=op["keep"])
    except TableOperationError as exc:
        return {"ok": False, "code": exc.code}
    return {"ok": True, "canonical": serialize(result)}


FENCE_DOCS = [
    "```skh-table\nA\n```\n",
    "~~~skh-table\nA\n~~~\n",
    "````skh-table\nA\n```\nB\n````\n",
    "```skh-table\nA\n```   \n",
    "```skh-table\nA\n``` \nB\n```\n",
    "```skh-table\nA\n    ```\nB\n```\n",
    "   ```skh-table\n  A\n     B\n   ```\n",
    "```skh-table x\nA\n```\n",
    "```skh-table\x1cx\nA\n```\n",
    "```skh-table﻿x\nA\n```\n",
    "```skh-table x\nA\n```\n",
    "```skh-table\nA\n",
    "```md\n```skh-table\nA\n```\n```\n",
    "````md\n```skh-table\nA\n```\n````\n",
    "~~~\n```skh-table\nA\n```\n~~~\n",
    "Абзац\n```skh-table\nA\n```\n",
    "```skh-table\r\nA\r\n```\r\n",
    "\t```skh-table\nA\n```\n",
    "> ```skh-table\n> A\n> ```\n",
    "- ```skh-table\n  A\n  ```\n",
    "``` skh-table\nA\n```\n",
    "```skh-table`x\nA\n```\n",
    "~~~skh-table`x\nA\n~~~\n",
    "```skh-table\nA\n~~~\n```\n",
    "<div>\n```skh-table\nA\n```\n</div>\n",
    "    x\n```skh-table\nA\n```\n",
]


def _py_blocks(text: str) -> list[str]:
    return [t.content for t in _PARSER.parse(text) if t.type == "fence" and t.level == 0 and is_structured_info(t.info)]


GFM_SOURCES = [
    "| a | b |\n| --- | --- |\n| [[SEM-ARCH-001]] | x |\n",
    "| a | b |\n| --- | --- |\n| [[SEM-ARCH-001\\|подпись]] | x |\n",
    "| a | b |\n| --- | --- |\n| [[SEM-ARCH-001#раздел]] | x |\n",
    "| a | [[SEM-ARCH-001]] |\n| --- | --- |\n| 1 | 2 |\n",
    "| a | b |\n| --- | --- |\n| `[[SEM-ARCH-001]]` | x |\n",
    "| a | b |\n| --- | --- |\n| \\[[SEM-ARCH-001]] | x |\n",
    "| a | b |\n| --- | --- |\n| [ [SEM-ARCH-001] ] | x |\n",
    "| a | b |\n| --- | --- |\n| [[[SEM-ARCH-001]]] | x |\n",
    "| a | b |\n| --- | --- |\n| [[SEM-ARCH-001 | x ]] |\n",
    "| a | b |\n| :--- | ---: |\n| [ссылка](SEM-ARCH-001.md) | a \\| b |\n",
    "| a | b |\n| --- | --- |\n| x\ty | z |\n",
]


def _backend_wikilinks_in_gfm(src: str) -> int:
    from app.domain.wikilinks import extract_wikilinks

    return len(extract_wikilinks(src))


@pytest.fixture(scope="module")
def ts_results() -> dict[str, Any]:
    rng = random.Random(20261204)
    vectors = {"parse": _mutations(rng) + [src for _, src, _ in EXPLICIT], "ops": _ops(rng), "blocks": FENCE_DOCS,
               "convert": GFM_SOURCES}
    path = HERE / "node" / "vectors.json"
    path.write_text(json.dumps(vectors, ensure_ascii=True), encoding="utf-8")
    proc = subprocess.run(["node", str(NODE_DIR / "diff.cjs"), str(path)], capture_output=True, text=True,
                          timeout=120, check=False)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return {"vectors": vectors, "ts": json.loads(proc.stdout)}


def test_parse_codes_and_canonical_forms_agree(ts_results: dict[str, Any]) -> None:
    vectors, ts = ts_results["vectors"], ts_results["ts"]
    mismatches = []
    n_ok = n_err = 0
    for src, t in zip(vectors["parse"], ts["parse"], strict=True):
        p = _py_parse(src)
        n_ok += p["ok"]
        n_err += not p["ok"]
        t_cmp = {k: v for k, v in t.items() if k != "message"}
        if p != t_cmp:
            mismatches.append({"src": src[:160], "py": p, "ts": t_cmp})
    print(f"PARSE vectors={len(vectors['parse'])} py_ok={n_ok} py_err={n_err} mismatches={len(mismatches)}")
    for m in mismatches[:20]:
        print("MISMATCH", json.dumps(m, ensure_ascii=True)[:400])
    assert mismatches == []


def test_canonical_form_is_a_fixed_point(ts_results: dict[str, Any]) -> None:
    for src in ts_results["vectors"]["parse"]:
        p = _py_parse(src)
        if p["ok"]:
            again = _py_parse(p["canonical"])
            assert again == p, src[:200]


def test_merge_unmerge_agree(ts_results: dict[str, Any]) -> None:
    vectors, ts = ts_results["vectors"], ts_results["ts"]
    mismatches = []
    for op, t in zip(vectors["ops"], ts["ops"], strict=True):
        p = _py_op(op)
        if p != t:
            mismatches.append({"op": {k: v for k, v in op.items() if k != "source"}, "py": p, "ts": t})
    print(f"OPS n={len(vectors['ops'])} mismatches={len(mismatches)} ok={sum(1 for o in ts['ops'] if o.get('ok'))}")
    for m in mismatches[:10]:
        print("MISMATCH", json.dumps(m, ensure_ascii=False)[:400])
    assert mismatches == []


def test_merge_then_unmerge_restores_leaves(ts_results: dict[str, Any]) -> None:
    """unmerge(merge(T, ids)) == T for leaf cells (Python side, on the 4x4 grid)."""
    src = next(op["source"] for op in ts_results["vectors"]["ops"] if '"g00"' in op["source"])
    table = parse_table(src)
    rng = random.Random(7)
    for _ in range(200):
        ids = rng.sample([c.id for c in table.cells], rng.randint(2, 5))
        try:
            m = merge(table, ids)
        except TableOperationError:
            continue
        new = next(c for c in m.cells if c.id not in {x.id for x in table.cells})
        assert serialize(unmerge(m, new.id)) == serialize(table)


def test_block_detection_agrees_with_server_top_level_fences(ts_results: dict[str, Any]) -> None:
    vectors, ts = ts_results["vectors"], ts_results["ts"]
    mismatches = []
    for text, t in zip(vectors["blocks"], ts["blocks"], strict=True):
        p = _py_blocks(text)
        if p != t:
            mismatches.append({"text": text, "py": p, "ts": t})
    for m in mismatches:
        print("BLOCK_MISMATCH", json.dumps(m, ensure_ascii=True))
    assert mismatches == []


def test_gfm_conversion_refuses_every_backend_wikilink(ts_results: dict[str, Any]) -> None:
    """A-G4-04 (lib): every GFM table in which the BACKEND sees a WikiLink is refused by fromMarkdownTable."""
    vectors, ts = ts_results["vectors"], ts_results["ts"]
    rows = []
    for src, t in zip(vectors["convert"], ts["convert"], strict=True):
        links = _backend_wikilinks_in_gfm(src)
        rows.append((links, t["ok"], t.get("message", "")[:90]))
        if links:
            assert not t["ok"] and "WikiLink" in t["message"], (src, t)
        if t["ok"]:  # what the lib writes is a valid block, a fixed point on the server
            p = _py_parse(t["canonical"])
            assert p == {"ok": True, "canonical": t["canonical"]}, (src, p)
    for r in rows:
        print("CONVERT", r)


def test_explicit_cases_same_code_python_and_ts(ts_results: dict[str, Any]) -> None:
    """A-G4-05/06: explicit hostile cases — expected code, identical in Python and TS."""
    ts = ts_results["ts"]["parse"][-len(EXPLICIT):]
    bad = []
    for (name, src, expected), t in zip(EXPLICIT, ts, strict=True):
        p = _py_parse(src)
        got_py = "OK" if p["ok"] else p["code"]
        got_ts = "OK" if t.get("ok") else t.get("code")
        print(f"EXPLICIT {name:18s} py={got_py:12s} ts={got_ts}")
        if not (got_py == got_ts == expected):
            bad.append((name, expected, got_py, got_ts))
    assert bad == [], bad
