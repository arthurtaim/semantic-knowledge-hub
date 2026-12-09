"""Probe: what does the M14 document-graph path DEMO-ADR-005 -> DEMO-GOV-004 return (the test accepts two outcomes)?"""
import shutil, tempfile, json
from pathlib import Path
from tests.conftest import FIXTURES_DIR
from tests.test_m14_graph_tool import Harness, OWNER
tmp = Path(tempfile.mkdtemp(prefix="probe-"))
root = tmp / "knowledge"; shutil.copytree(FIXTURES_DIR, root)
h = Harness(root, tmp / "s.sqlite3", {}, m14=True)
r = h.call(OWNER, {"operation": "path", "document_id": "DEMO-ADR-005", "target_id": "DEMO-GOV-004"})
print("status", r.payload["status"], "paths", [p["length"] for p in r.payload["paths"]], "trunc", r.payload["truncation"])
h.close(); shutil.rmtree(tmp)
