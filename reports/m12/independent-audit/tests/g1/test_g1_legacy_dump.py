"""A-CROSS-07 helper: dump what legacy documents (no M12 metadata) read as, for a cross-tree comparison.
Writes JSON to $AUD_DUMP (if set). Run on phase-g0 and on tip; compare only the keys that existed before."""

from __future__ import annotations

import json
import os
from typing import Any


def test_dump_legacy_reads(make_client, full_workspace, settings_factory) -> None:
    c = make_client(local_knowledge_dir=full_workspace)
    out: dict[str, Any] = {}
    lst = c.get("/api/documents?size=100&page=1").json()
    lst2 = c.get("/api/documents?size=100&page=2").json()
    items = lst["items"] + lst2["items"]
    out["list_total"] = lst["total"]
    out["list"] = {d["id"]: d for d in items}
    out["detail"] = {d["id"]: c.get(f"/api/documents/{d['id']}").json() for d in items}
    out["tree"] = c.get("/api/documents/tree").json()
    for sort in ("title", "updated", "status", "importance"):
        out[f"sort_{sort}"] = [d["id"] for d in c.get(f"/api/documents?sort={sort}&size=100").json()["items"]]
    path = os.environ.get("AUD_DUMP")
    if path:
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(out, fh, ensure_ascii=False, sort_keys=True, default=str)
    assert out["list_total"] >= 80
