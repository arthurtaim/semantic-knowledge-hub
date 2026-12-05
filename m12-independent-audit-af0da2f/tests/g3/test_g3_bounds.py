"""G3 audit — bounded processing (A-G3-11). Each call is time-boxed; sizes stay within the app's own limits
(MAX_PROPOSED_CHARS / max_document_bytes = 512 KiB). Tests assert the CORRECT (bounded) behaviour."""

from __future__ import annotations

import time

from audit_fx import doc
from g3_fx import install_spy, propose, q, reply, review, review_draft
from tests.conftest import write_doc

LIMIT_S = 5.0


def _timed(fn, *a, **k):
    t = time.perf_counter()
    out = fn(*a, **k)
    return out, time.perf_counter() - t


def test_a_g3_11_thousand_broken_links_and_related_ids(make_client, workspace):
    body = "# Ссылки\n\n" + "\n".join(f"Ссылка [[AUD-NOPE-{i}]] номер {i}." for i in range(1000)) + "\n"
    ids = ", ".join(f"AUD-GONE-{i}" for i in range(1000))
    write_doc(workspace, "AUD-B-1.md", doc("AUD-B-1", body, extra=f"related_ids: [{ids}]\n"))
    c = make_client()
    res, dt = _timed(review, c, "AUD-B-1")
    print(f"BOUNDS broken_links: {dt:.2f}s findings={len(res['findings'])}")
    assert dt < LIMIT_S
    assert len(res["findings"]) <= 200 and any("links/1" in n for n in res["notes"])


def test_a_g3_11_many_sections_pinned_template(make_client, workspace):
    body = "\n".join(f"## Назначение\n\n## Источник и получатель\n\nТребует уточнения {i}\n" for i in range(3000))
    write_doc(
        workspace,
        "AUD-SEC-1.md",
        doc("AUD-SEC-1", "# Т\n\n" + body, typ="integration", extra="template: integration\ntemplate_version: 2\n"),
    )
    c = make_client()
    res, dt = _timed(review, c, "AUD-SEC-1")
    print(f"BOUNDS sections: {dt:.2f}s findings={len(res['findings'])}")
    assert dt < LIMIT_S and len(res["findings"]) <= 200


def test_a_g3_11_very_long_line(make_client, workspace):
    line = " ".join(f"Набор DATASET-K{i} обновляется ежедневно." for i in range(5000))  # ~400 KB UTF-8, one line
    write_doc(workspace, "AUD-LP-1.md", doc("AUD-LP-1", "# П\n\n" + line.replace("ежедневно", "еженедельно") + "\n"))
    write_doc(workspace, "AUD-L-1.md", doc("AUD-L-1", "# Л\n\n" + line + "\n", extra="related_ids: [AUD-LP-1]\n"))
    c = make_client()
    res, dt = _timed(review, c, "AUD-L-1")
    print(f"BOUNDS long_line: {dt:.2f}s findings={len(res['findings'])}")
    assert dt < LIMIT_S and len(res["findings"]) <= 200


def test_a_g3_11_frequency_rule_pairwise_claims(make_client, workspace):
    """Claims of the reviewed document × claims of each linked approved document — no matching subject at all, so
    nothing is found and nothing caps the loop."""
    subj = "\n".join(f"Набор DATASET-A{i} обновляется ежедневно." for i in range(5000))  # ~200 KB
    part = "\n".join(f"Набор DATASET-B{i} обновляется еженедельно." for i in range(5000))
    write_doc(workspace, "AUD-FP-1.md", doc("AUD-FP-1", "# П\n\n" + part + "\n"))
    write_doc(workspace, "AUD-F-1.md", doc("AUD-F-1", "# Ф\n\n" + subj + "\n", extra="related_ids: [AUD-FP-1]\n"))
    c = make_client()
    res, dt = _timed(review, c, "AUD-F-1")
    print(f"BOUNDS pairwise 5000x5000: {dt:.2f}s findings={len(res['findings'])}")
    assert dt < LIMIT_S


def test_a_g3_11_frequency_rule_pairwise_claims_draft_many_subjects(make_client, workspace):
    """A PROPOSAL author controls the reviewed text only. Many identifiers per sentence multiply the claims."""
    part = "\n".join(f"Набор DATASET-B{i} обновляется еженедельно." for i in range(2000))
    write_doc(workspace, "AUD-FP-2.md", doc("AUD-FP-2", "# П\n\n" + part + "\n"))
    write_doc(workspace, "AUD-F-2.md", doc("AUD-F-2", "# Ф\n\nКороткий синтетический текст документа.\n", extra="related_ids: [AUD-FP-2]\n"))
    c = make_client()
    raw = c.get("/api/documents/AUD-F-2").json()["raw"]
    keys = " ".join(f"K-{j}" for j in range(40))
    many = "\n".join(f"Ряд {i}: {keys} обновляются ежедневно." for i in range(500))  # 20 000 claims, ~240 KB
    draft = propose(c, "AUD-F-2", raw + "\n" + many + "\n")
    res, dt = _timed(review_draft, c, draft)
    print(f"BOUNDS pairwise draft 20000x2000: {dt:.2f}s findings={len(res['findings'])}")
    assert dt < LIMIT_S


def test_a_g3_11_model_verification_large_document(make_client, workspace):
    """The model layer verifies quotes ON THE EVENT LOOP (not in a thread). 80 quotes (20 findings × 4, ~110 chars: the 16 KiB reply cap)
    that are not found, against a ~440 KB synthetic body."""
    body = "\n".join(f"Синтетическая строка номер {i} с текстом для проверки." for i in range(4500))
    write_doc(workspace, "AUD-BIG-1.md", doc("AUD-BIG-1", "# Б\n\n" + body + "\n"))
    c = make_client(quality_review_model_enabled=True)
    fake = "несуществующая цитата " * 22
    install_spy(
        c,
        reply(
            *[
                {"category": "unclear_definition", "statement": f"s{i}", "quotes": [q("AUD-BIG-1", fake[:110] + str(i * 4 + j)) for j in range(4)]}
                for i in range(20)
            ]
        ),
    )
    res, dt = _timed(review, c, "AUD-BIG-1", mode="ai")
    print(f"BOUNDS model verify: {dt:.2f}s rejected={res['model_rejected']}")
    assert res["model_rejected"] == {"quote_not_found": 20}
    assert dt < LIMIT_S


def test_a_g3_11_request_bounds(make_client, workspace):
    write_doc(workspace, "AUD-RB-1.md", doc("AUD-RB-1", "# Р\n\nКороткий синтетический текст документа.\n"))
    c = make_client()
    r = c.post("/api/documents/AUD-RB-1/quality-review", json={"base_revision": "x" * 2_000_000})
    assert r.status_code == 422
    r = c.post(f"/api/quality-reviews/{'r' * 65}/findings/f/decision", json={"decision": "confirmed"})
    assert r.status_code == 422
    r = c.get(f"/api/documents/{'A' * 129}/quality-review")
    assert r.status_code == 422
