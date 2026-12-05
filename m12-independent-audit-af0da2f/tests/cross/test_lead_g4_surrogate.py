"""Lead auditor's own minimal probe of G4-F1 (flag at its DEFAULT, i.e. OFF): one document whose skh-table JSON has a
lone-surrogate escape in a cell id. Asserts the CORRECT behaviour (so it fails on the defect)."""
import pytest
from audit_fx import doc
from tests.conftest import write_doc

BLOCK = '```skh-table\n{"schema":"skh-table/1","rows":1,"columns":1,"cells":[{"id":"\\ud800","r":0,"c":0,"rowspan":1,"colspan":1,"text":"x"}]}\n```'


@pytest.mark.parametrize("route", ["/api/knowledge/issues", "/api/documents/AUD-LEAD-SUR", "/api/documents", "/api/documents/SEM-ARCH-001"])
def test_lone_surrogate_block_flag_default(make_client, workspace, route):
    write_doc(workspace, "AUD-LEAD-SUR.md", doc("AUD-LEAD-SUR", f"# Т\n\nТекст.\n\n{BLOCK}\n"))
    c = make_client()
    assert c.get("/api/session").json()["features"]["structured_tables"] is False
    r = c.get(route)
    print(route, r.status_code, r.text[:120])
    assert r.status_code == 200, (route, r.status_code)
