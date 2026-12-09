"""P04: the T33 re-check drops ONE edge of a multi-edge path — what remains of the path?

Path S → INT-3 → T: `INT-3 reads_from S` declared in AUD-INT-00A, `INT-3 writes_to T` declared in AUD-INT-00B. While the
workflow runs, AUD-INT-00B changes revision (an edit of its body; the relation is still declared). recheck_links drops
the writes_to link (its declaring document changed); the reads_from link stays as «Путь 1». Variant b: AUD-INT-00B is
hidden (revoked) instead.
"""

from __future__ import annotations

import json
import sys

from probe_lib import app_client, ask, doc, ent, make_kb, rel, show

variant = sys.argv[1] if len(sys.argv) > 1 else "edit"
docs = [
    doc("AUD-SRC-001", type_="source", entities=[ent("SYS-S", "system", "Источник Альфа"), ent("SYS-T", "system", "Приёмник Бета")]),
    doc("AUD-INT-00A", entities=[ent("INT-3", "integration", "Поток Три")], entity_relations=[rel("INT-3", "reads_from", "SYS-S")]),
    doc("AUD-INT-00B", entity_relations=[rel("INT-3", "writes_to", "SYS-T")]),
]
root = make_kb("p04" + variant, docs)
client = app_client(root, m14=True, tag="p04" + variant)
container = client.app.state.container
original = container.orchestrator.specialists["graph_analysis"]
hidden: set[str] = set()

if variant == "hide":
    inner = container.knowledge._repository
    from probe_lib import Scoped

    scoped = Scoped(inner, {})
    container.knowledge._repository = scoped


async def mutate_after(ctx, step):  # type: ignore[no-untyped-def]
    out = await original(ctx, step)
    if variant == "edit":
        path = root / "AUD-INT-00B.md"
        path.write_text(path.read_text(encoding="utf-8") + "\nДобавлен абзац о мониторинге.\n", encoding="utf-8")
    else:
        container.knowledge._repository.hidden = {"*": frozenset({"AUD-INT-00B"})}
    return out


container.orchestrator.specialists = {**container.orchestrator.specialists, "graph_analysis": mutate_after}
body = ask(client, "Как данные из Источник Альфа попадают в Приёмник Бета?")
wf = body["workflow"]
show("answer", body["answer"])
show("links", json.dumps([{k: l.get(k) for k in ("source", "relation", "target", "direction", "path", "declared_in")} for l in wf["links"]], ensure_ascii=False))
show("dropped_links", wf.get("dropped_links"))
show("state", wf.get("state"))
show("facts", [(f["operation"], f["label"], [i["title"] for i in f.get("items", [])]) for f in body.get("system_facts", [])])
