import app
from audit_fx import doc
from tests.conftest import write_doc


def test_harness_uses_audited_tree(make_client, workspace):
    assert "/skh-m12-independent-audit/" in app.__file__, app.__file__
    write_doc(workspace, "AUD-SMOKE-1.md", doc("AUD-SMOKE-1", "# Тест\n\nСинтетический текст.\n"))
    c = make_client()
    r = c.get("/api/documents/AUD-SMOKE-1")
    assert r.status_code == 200, r.text
    s = c.get("/api/session").json()
    print("SESSION_FEATURES", {k: v for k, v in s.items() if "enabled" in k or k == "features"})
