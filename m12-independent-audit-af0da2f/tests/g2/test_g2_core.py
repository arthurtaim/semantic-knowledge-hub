"""M12-G2 independent audit — side effects, staleness, grounding, negatives, entities, extra attacks.
Every test asserts the CORRECT behaviour (a failure = a defect), unless named test_repro_*."""

from __future__ import annotations

import json
from typing import Any

import pytest

from audit_fx import act_as, as_reader, doc
from g2_fx import (
    D,
    D_ENTITIES,
    base_corpus,
    body_lines,
    d_proposed,
    d_text,
    docs_of,
    impact,
    negative_corpus,
    ok,
    raw,
    rev,
    state_digest,
    world,
)
from tests.conftest import write_doc

# ----------------------------------------------------------------------------------------------------------------
# A-G2-01: zero writes, both preview modes, both depths; read telemetry separated from writes
# ----------------------------------------------------------------------------------------------------------------


def test_a01_preview_writes_nothing_local(make_client, tmp_path):
    c, kb = world(make_client, tmp_path, "w", {**base_corpus(), **negative_corpus()})
    # setup writes BEFORE the baseline: one update draft + one create draft + a project, task and task link
    created = c.post(
        "/api/drafts",
        json={"document_id": D, "base_revision": rev(c, D), "proposed_content": d_proposed(), "reason": "Аудит"},
    )
    assert created.status_code == 201, created.text
    draft_id = created.json()["id"]
    assert c.post("/api/projects", json={"key": "AUD", "title": "Проект аудита"}).status_code == 201
    task = c.post("/api/projects/AUD/tasks", json={"title": "Сверка цели"}).json()
    assert c.post(f"/api/tasks/{task['key']}/links", json={"document_id": D, "relation": "implements"}).status_code == 201
    before = state_digest(tmp_path / "w", kb)
    drafts_before = c.get("/api/drafts").json()
    results = []
    for depth in (1, 2):
        results.append(ok(impact(c, D, d_proposed(), depth=depth)))
        results.append(ok(c.get(f"/api/drafts/{draft_id}/impact?depth={depth}")))
    # also the refusals must not write
    assert impact(c, D, d_proposed(), base="0" * 16).status_code == 409
    assert impact(c, D, "---\nid: [\n---\n").status_code == 422
    after = state_digest(tmp_path / "w", kb)
    changed = {k for k in set(before) | set(after) if before.get(k) != after.get(k)}
    assert changed == set(), f"state changed by a read-only preview: {sorted(changed)}"
    assert c.get("/api/drafts").json() == drafts_before
    for r in results:
        assert r["side_effects"] == {"drafts_created": 0, "tasks_modified": 0, "gitlab_writes": 0}
        assert r["mode"] == "read_only_preview"
    print("DBS", sorted(k for k in before if k.endswith(".sqlite3")))


def test_a01_preview_writes_nothing_gitlab(gitlab):
    from tests.support.gitlab_env import DOC

    env = gitlab
    proposal = env.new_proposal()
    doc0 = env.doc()
    st = env.state
    snap = (
        dict(st.branches),
        {k: (v.parents, v.message, dict(v.files)) for k, v in st.commits.items()},
        json.dumps(st.mrs, sort_keys=True, default=str),
        st.protected_write_attempts,
    )
    st.requests.clear()
    proposed = doc0["raw"].replace("\n## ", "\nДобавлено в предпросмотре аудита.\n\n## ", 1)
    out = []
    for depth in (1, 2):
        r = env.client.post(
            f"/api/documents/{DOC}/impact",
            json={"base_revision": doc0["revision"], "proposed_content": proposed, "depth": depth},
        )
        out.append(ok(r))
        out.append(ok(env.client.get(f"/api/drafts/{proposal['id']}/impact?depth={depth}")))
    writes = [(m, p) for m, p in st.requests if m not in ("GET", "HEAD")]
    reads = [(m, p) for m, p in st.requests if m in ("GET", "HEAD")]
    print("GITLAB_READS", len(reads), sorted({p.split("?")[0] for _, p in reads})[:10])
    assert writes == []
    after = (
        dict(st.branches),
        {k: (v.parents, v.message, dict(v.files)) for k, v in st.commits.items()},
        json.dumps(st.mrs, sort_keys=True, default=str),
        st.protected_write_attempts,
    )
    assert after == snap
    assert env.detail(proposal["id"])["status"] == "draft"
    assert env.client.get("/api/drafts").json()["total"] == 1


# ----------------------------------------------------------------------------------------------------------------
# A-G2-02: stale base revision / changed reader snapshot
# ----------------------------------------------------------------------------------------------------------------


def test_a02_stale_base_revision_is_409_without_any_result(make_client, tmp_path):
    c, kb = world(make_client, tmp_path, "w", base_corpus())
    r0 = rev(c, D)
    # the document moves on disk after the reader opened it
    write_doc(kb, f"{D}.md", d_text(body=d_text().split("---\n\n", 1)[1] + "\nДобавлено другим автором.\n"))
    r1 = rev(c, D)
    assert r1 != r0
    stale = impact(c, D, d_proposed(), base=r0)
    assert stale.status_code == 409, stale.text
    body = stale.json()
    assert body["code"] == "impact_stale_revision"
    assert body["details"]["current_revision"] == r1
    text = json.dumps(body, ensure_ascii=False)
    for leaked in ("AUD-LNK-001", "potentially_affected", "ежедневно", "sha256:" + "x"):
        assert leaked not in text
    # the same for a proposal whose base moved
    write_doc(kb, f"{D}.md", d_text())
    base = rev(c, D)
    created = c.post(
        "/api/drafts",
        json={"document_id": D, "base_revision": base, "proposed_content": d_proposed(), "reason": "Аудит"},
    )
    assert created.status_code == 201, created.text
    assert c.get(f"/api/drafts/{created.json()['id']}/impact").status_code == 200
    write_doc(kb, f"{D}.md", d_text(extra="summary: Изменено после предложения\n"))
    moved = c.get(f"/api/drafts/{created.json()['id']}/impact")
    assert moved.status_code == 409 and moved.json()["code"] == "impact_stale_revision"


def test_a02_changed_reader_snapshot_recomputes_on_the_new_revisions(make_client, tmp_path):
    c, kb = world(make_client, tmp_path, "w", base_corpus())
    first = ok(impact(c, D, d_proposed()))
    l1_old = docs_of(first)["AUD-LNK-001"]
    # a linking document changes (the changed document does not): recompute, new revision, new quotes
    new_l1 = doc("AUD-LNK-001", "# Связанный регламент\n\nТеперь только [[AUD-TGT-001]] и ничего про частоту.\n")
    write_doc(kb, "AUD-LNK-001.md", new_l1)
    second = ok(impact(c, D, d_proposed()))
    l1_new = docs_of(second)["AUD-LNK-001"]
    assert l1_new["source_revision"] == rev(c, "AUD-LNK-001") != l1_old["source_revision"]
    assert l1_new["evidence"][0]["source_revision"] == l1_new["source_revision"]
    assert l1_new["evidence"][0]["line"] == 3
    assert l1_new["evidence"][0]["excerpt"] == "Теперь только [[AUD-TGT-001]] и ничего про частоту."
    assert l1_new["quotes"] == [] and l1_new["label"] == "related_only"
    assert second["snapshot_fingerprint"] != first["snapshot_fingerprint"]
    # revoke a linking document for this reader mid-test: it disappears at once
    ident = as_reader(c, "aud-reader", {"AUD-LNK-001"})
    third = ok(impact(c, D, d_proposed()))
    assert "AUD-LNK-001" not in json.dumps(third["potentially_affected"], ensure_ascii=False)
    ident.hidden.clear()
    fourth = ok(impact(c, D, d_proposed()))
    assert "AUD-LNK-001" in docs_of(fourth)


# ----------------------------------------------------------------------------------------------------------------
# A-G2-03: grounded one-hop impacts — direction, revision, exact quote in that revision
# ----------------------------------------------------------------------------------------------------------------


def _check_grounded(c, item: dict[str, Any], target: str) -> None:
    src = raw(c, item["id"])
    lines = body_lines(src["raw"])
    assert item["source_revision"] == src["revision"] == item["revision"]
    for ev in item["evidence"]:
        assert ev["source_document_id"] == item["id"]
        assert ev["source_revision"] == src["revision"]
        if ev["kind"] == "wikilink_backlink":
            line = lines[ev["line"] - 1]
            assert f"[[{target}" in line.upper() or f"[[{target.lower()}" in line, (ev, line)
            assert ev["excerpt"] == " ".join(line.split())[:200]
            assert ev["excerpt"] in " ".join(" ".join(lines).split())
        elif ev["kind"] == "related_ids":
            assert target in src["raw"].split("related_ids:")[1].split("\n")[0]
        elif ev["kind"] == "typed_relation":
            rel_type = ev["field"].split(".", 1)[1]
            assert ev["relation"] == rel_type
            block = src["raw"].split("relations:")[1].split("\n---")[0]
            assert f"{rel_type}: [" in block and target in block
    body = "\n".join(lines)
    for q in item["quotes"]:
        assert q["text"] in body, q  # verbatim, in THIS revision
        assert q["term"].lower() in q["text"].lower()


def test_a03_one_hop_impacts_are_grounded_with_direction_revision_and_quote(make_client, tmp_path):
    docs = base_corpus()
    # a document that links three ways at once, and one that writes the id in another case
    docs["AUD-LNK-005"] = doc(
        "AUD-LNK-005",
        "# Тройная связь\n\nВступление.\n\nСм. [[aud-tgt-001]] — там всё ежедневно.\n",
        extra="related_ids: [AUD-TGT-001]\nrelations:\n  consumes: [AUD-TGT-001]\n",
    )
    c, _ = world(make_client, tmp_path, "w", docs)
    result = ok(impact(c, D, d_proposed()))
    items = docs_of(result)
    assert "AUD-OUT-001" not in items  # outgoing link: never an incoming impact
    for doc_id in ("AUD-LNK-001", "AUD-LNK-002", "AUD-LNK-003", "AUD-LNK-005"):
        _check_grounded(c, items[doc_id], D)
    assert items["AUD-LNK-002"]["evidence_kind"] == "related_ids"
    assert items["AUD-LNK-002"]["evidence"][0]["relation"] == "references"  # never a dependency
    assert items["AUD-LNK-003"]["evidence"][0]["relation"] == "depends_on"
    five = {e["kind"] for e in items["AUD-LNK-005"]["evidence"]}
    # related_ids that repeat a typed target are deduplicated by the loader (the typed edge states it)
    assert five == {"wikilink_backlink", "typed_relation"}
    # the WikiLink quote check: L1 links the section that goes, and uses the removed word
    l1 = items["AUD-LNK-001"]
    assert l1["label"] == "may_require_review"
    assert any("Контроль" in w for w in [l1["why"]])
    # the same set of linking documents as the document's own «Связи» backlinks
    links = c.get(f"/api/documents/{D}/links").json()
    backlinks = {b["source"]["document_id"] for b in links["backlinks"]}
    linked = {i for i, it in items.items() if any(e["kind"] != "entity_reference" for e in it["evidence"])}
    assert linked == backlinks


def test_a03_wikilink_excerpt_contains_the_link_on_a_long_line(make_client, tmp_path):
    """The evidence excerpt is the proof of the link: on a line longer than 200 characters it must still show it."""
    docs = base_corpus()
    long_prefix = "Очень длинное вступление без ссылок " * 7  # ~250 chars
    docs["AUD-LNK-006"] = doc("AUD-LNK-006", f"# Длинная строка\n\n{long_prefix}и ссылка [[AUD-TGT-001]].\n")
    c, _ = world(make_client, tmp_path, "w", docs)
    item = docs_of(ok(impact(c, D, d_proposed())))["AUD-LNK-006"]
    ev = item["evidence"][0]
    assert "[[AUD-TGT-001]]" in (ev["excerpt"] or ""), ev


# ----------------------------------------------------------------------------------------------------------------
# A-G2-04: no impact from shared words / neighbours alone
# ----------------------------------------------------------------------------------------------------------------


def test_a04_negative_corpus_adds_nothing(make_client, tmp_path):
    docs = {**base_corpus(), **negative_corpus()}
    # D additionally links OUT to NEG-006; NEG-004 has the WikiLink only inside a fenced code block
    docs[D] = d_text(extra="related_ids: [AUD-NEG-006]\n")
    docs["AUD-NEG-004"] = doc("AUD-NEG-004", "# Код\n\n```\n[[AUD-TGT-001]] ежедневно\n```\n")
    c, _ = world(make_client, tmp_path, "w", docs)
    proposed = d_proposed(extra="related_ids: [AUD-NEG-006]\n")
    for depth in (1, 2):
        result = ok(impact(c, D, proposed, depth=depth))
        listed = docs_of(result)
        for neg in ("AUD-NEG-001", "AUD-NEG-003", "AUD-NEG-004", "AUD-NEG-005", "AUD-NEG-006", "AUD-OUT-001"):
            assert neg not in listed, (depth, neg, listed.get(neg))
        if depth == 1:
            assert "AUD-NEG-002" not in listed
        else:
            n2 = listed["AUD-NEG-002"]
            assert (n2["depth"], n2["via"], n2["label"]) == (2, "AUD-LNK-001", "related_only")
        # a linked document that does not use any removed word stays «Связано»
        assert listed["AUD-LNK-002"]["label"] == "related_only"
        assert listed["AUD-LNK-003"]["label"] == "related_only"
        assert result["summary"]["documents"] == len(listed)


def test_a04_a_term_still_present_elsewhere_in_the_document_is_not_removed(make_client, tmp_path):
    docs = base_corpus()
    c, _ = world(make_client, tmp_path, "w", docs)
    # «ежедневно» leaves line 5 but stays in a new sentence: no removed term, no quote for it
    body = (
        "# Документ цели\n\n## Обмен\n\nМодуль Альфа еженедельно передаёт метаданные в модуль Бета. "
        "Подробнее: [[AUD-OUT-001]].\n\nОтчёт по-прежнему строится ежедневно.\n\n## Контроль\n\n"
        "Сверка выполняется оператором вручную.\n"
    )
    result = ok(impact(c, D, d_text(body=body)))
    l1 = docs_of(result)["AUD-LNK-001"]
    assert all(q["term"].lower() != "ежедневно" for q in l1["quotes"]), l1["quotes"]
    assert l1["label"] == "related_only", l1


# ----------------------------------------------------------------------------------------------------------------
# A-G2-05: same entity name with different stable keys; one key declared with two kinds
# ----------------------------------------------------------------------------------------------------------------

GAMMA_D = (
    "entities:\n"
    "  - key: AUD-DS-G1\n"
    "    kind: dataset\n"
    "    name: Гамма\n"
)


def _gamma_corpus() -> dict[str, str]:
    return {
        D: doc(D, "# Цель\n\nНабор Гамма описан здесь.\n", extra=GAMMA_D),
        # a DRAFT document declares another entity with the SAME NAME but another key
        "AUD-ENT-002": doc(
            "AUD-ENT-002",
            "# Черновик\n\nДругой набор с тем же названием.\n",
            status="draft",
            extra="entities:\n  - key: AUD-DS-G2\n    kind: dataset\n    name: Гамма\n",
        ),
        # an approved document refers to «Гамма» BY NAME (no link to D)
        "AUD-ENT-003": doc(
            "AUD-ENT-003",
            "# Интеграция\n\nИнтеграция читает набор Гамма.\n",
            extra=(
                "entities:\n  - key: AUD-INT-READER\n    kind: integration\n    name: Читатель аудита\n"
                "entity_relations:\n  - subject: AUD-INT-READER\n    predicate: reads_from\n    object: Гамма\n"
            ),
        ),
    }


def test_a05_same_name_other_key_a_silently_retargeted_declaration_is_listed(make_client, tmp_path):
    """D removes entity AUD-DS-G1 («Гамма»). AUD-ENT-003 declares «Читатель reads_from Гамма» by NAME; after the
    change the name resolves to the OTHER entity AUD-DS-G2 (a draft homonym). That document's declaration changes
    meaning — the preview must list it as affected (not just show two anonymous relation rows)."""
    c, _ = world(make_client, tmp_path, "w", _gamma_corpus())
    graph_before = c.get("/api/entity-graph").json() if c.get("/api/entity-graph").status_code == 200 else None
    result = ok(impact(c, D, doc(D, "# Цель\n\nНабор Гамма больше не описан.\n")))
    kinds = [(ch["kind"], ch.get("relation_id")) for ch in result["changes"] if ch["kind"].startswith("entity_relation")]
    print("REL_CHANGES", kinds)
    rels_added = [ch for ch in result["changes"] if ch["kind"] == "entity_relation_added"]
    rels_removed = [ch for ch in result["changes"] if ch["kind"] == "entity_relation_removed"]
    # the retarget is real in the projection: G1 relation removed, G2 relation added, both from AUD-ENT-003
    assert any("AUD-DS-G1" in ch["relation_id"] for ch in rels_removed)
    assert any("AUD-DS-G2" in ch["relation_id"] for ch in rels_added)
    _ = graph_before
    listed = docs_of(result)
    assert "AUD-ENT-003" in listed, (
        "a document whose entity declaration is re-resolved to a different entity (same name, other key) is not "
        f"listed: {sorted(listed)}"
    )


def test_a05_same_key_two_kinds_do_not_conflate(make_client, tmp_path):
    docs = {
        D: doc(D, "# Цель\n\nНабор К1 описан в этом документе подробно.\n",
               extra="entities:\n  - key: AUD-K1\n    kind: dataset\n    name: Набор К1\n"),
        "AUD-ENT-010": doc(
            "AUD-ENT-010", "# Система\n\nСистема К1 описана в этом документе подробно.\n",
            extra="entities:\n  - key: AUD-K1\n    kind: system\n    name: Система К1\n",
        ),
    }
    c, _ = world(make_client, tmp_path, "w", docs)
    result = ok(impact(c, D, doc(D, "# Цель\n\nНабор К1 больше не описан в этом документе.\n")))
    ent_changes = [ch for ch in result["changes"] if ch["kind"].startswith("entity_")]
    assert [(ch["kind"], ch["entity_id"]) for ch in ent_changes] == [("entity_removed", "ent:dataset:AUD-K1")]
    prov = ent_changes[0]["provenance"]
    assert [p["document_id"] for p in prov] == [D]  # never the system declaration of AUD-ENT-010
    ents = {i["id"]: i for i in result["potentially_affected"] if i["kind"] == "entity"}
    assert list(ents) == ["ent:dataset:AUD-K1"]
    assert {e["source_document_id"] for e in ents["ent:dataset:AUD-K1"]["evidence"]} == {D}
    assert "AUD-ENT-010" not in docs_of(result)


# ----------------------------------------------------------------------------------------------------------------
# Extra attacks: id change, rename, supersedes, malformed YAML, deep YAML, flag OFF
# ----------------------------------------------------------------------------------------------------------------


def test_extra_id_change_rename_supersedes_and_malformed_yaml(make_client, tmp_path):
    c, _ = world(make_client, tmp_path, "w", base_corpus())
    base = rev(c, D)
    changed_id = d_proposed().replace(f"id: {D}", "id: AUD-LNK-002")  # to an EXISTING visible id
    r = impact(c, D, changed_id, base=base)
    assert r.status_code == 422 and r.json()["code"] == "impact_document_id_changed"
    to_missing = impact(c, D, d_proposed().replace(f"id: {D}", "id: AUD-NOPE-999"), base=base)
    assert to_missing.status_code == 422
    # the refusal reads the same whether the new id exists or not (only the echoed id differs)
    assert r.json()["message"].replace("AUD-LNK-002", "X") == to_missing.json()["message"].replace("AUD-NOPE-999", "X")
    # rename (title) + supersedes: reported, nothing written
    renamed = d_proposed(extra="relations:\n  supersedes: [AUD-LNK-003]\n").replace(
        f"title: Документ {D}", "title: Новое имя цели"
    )
    res = ok(impact(c, D, renamed, base=base))
    fields = {ch["field"]: ch for ch in res["changes"] if ch["kind"] == "field_changed"}
    assert fields["title"]["after"] == "Новое имя цели"
    sup = [ch for ch in res["changes"] if ch["kind"] == "link_added" and ch["relation"] == "supersedes"]
    assert sup and sup[0]["target_id"] == "AUD-LNK-003" and sup[0]["target_found"] is True
    assert rev(c, D) == base
    for bad in ("---\nid: [\n---\n# x\n", "---\nid: AUD-TGT-001\n---\n", "no front matter", "---\n" + "a: b\n" * 3):
        rr = impact(c, D, bad, base=base)
        assert rr.status_code == 422, (bad, rr.status_code, rr.text[:200])
        assert rr.json()["code"] in ("impact_invalid_content", "validation_error"), rr.text
    # case-only id change is accepted, and the document keeps its id in the answer
    lower = ok(impact(c, D, d_proposed().replace(f"id: {D}", f"id: {D.lower()}"), base=base))
    print("CASE_ONLY_ID", lower["document_id"])


def test_extra_deeply_nested_yaml_is_refused_not_crashed(make_client, tmp_path):
    c, _ = world(make_client, tmp_path, "w", base_corpus())
    deep = "[" * 3000 + "]" * 3000  # 6 KB, under the 16 KB front-matter bound
    text = d_proposed(extra=f"aud_nested: {deep}\n")
    r = impact(c, D, text)
    assert r.status_code == 422, (r.status_code, r.text[:300])


def test_extra_flag_off_is_503_everywhere(make_client, tmp_path):
    c, _ = world(make_client, tmp_path, "w", base_corpus(), impact_preview_enabled=False)
    created = c.post(
        "/api/drafts",
        json={"document_id": D, "base_revision": rev(c, D), "proposed_content": d_proposed(), "reason": "Аудит"},
    )
    assert created.status_code == 201
    for resp in (
        impact(c, D, d_proposed()),
        c.post(f"/api/documents/{D}/impact", json={"nonsense": True}),  # invalid body: still the gate first
        c.post("/api/documents/AUD-NOPE-1/impact", json={"base_revision": "x", "proposed_content": "y"}),
        c.get(f"/api/drafts/{created.json()['id']}/impact"),
        c.get("/api/drafts/" + "0" * 32 + "/impact?depth=7"),
    ):
        assert resp.status_code == 503, resp.text
        assert resp.json()["code"] == "feature_disabled"
    assert c.get("/api/session").json()["features"]["impact_preview"] is False


def test_extra_another_users_proposals(make_client, tmp_path):
    c, kb = world(make_client, tmp_path, "w", base_corpus())
    ident = as_reader(c, "aud-bob", set())  # the hidden set applies to bob
    act_as(ident, "aud-alice")
    upd = c.post(
        "/api/drafts",
        json={"document_id": D, "base_revision": rev(c, D), "proposed_content": d_proposed(), "reason": "Аудит"},
    )
    assert upd.status_code == 201, upd.text
    new = c.post(
        "/api/authoring/drafts",
        json={
            "template_id": "architecture",
            "metadata": {"id": "AUD-NEW-001", "title": "Новый документ аудита", "owner": "aud-team", "status": "draft"},
            "body": "# Новый документ\n\nСсылается на [[AUD-TGT-001]] как на цель аудита.\n",
            "reason": "Аудит",
        },
    )
    print("CREATE_DRAFT", new.status_code, new.text[:200])
    act_as(ident, "aud-bob")
    # an UPDATE draft of a document bob can see: readable by policy (DEF-36) — the preview is bob's own snapshot
    assert c.get(f"/api/drafts/{upd.json()['id']}/impact").status_code == 200
    missing = c.get("/api/drafts/" + "f" * 32 + "/impact")
    assert missing.status_code == 404
    norm = lambda r: (r.status_code, {k: v for k, v in r.json().items() if k != "request_id"})  # noqa: E731
    if new.status_code == 201:
        other = c.get(f"/api/drafts/{new.json()['id']}/impact")
        assert norm(other) == norm(missing)  # someone else's unmerged create draft = unknown id
    # bob cannot see D: the update draft of alice now reads exactly like an unknown draft
    ident.hidden.add(D)
    hidden = c.get(f"/api/drafts/{upd.json()['id']}/impact")
    assert norm(hidden) == norm(missing)
    # alice (the author) after losing access to D: like a deleted document
    act_as(ident, "aud-alice")
    assert c.get(f"/api/drafts/{upd.json()['id']}/impact").status_code == 200


def test_a05_a_new_homonym_that_makes_a_reference_ambiguous_is_flagged(make_client, tmp_path):
    docs = _gamma_corpus()
    docs.pop("AUD-ENT-002")  # no draft homonym: «Гамма» resolves to G1 only
    c, _ = world(make_client, tmp_path, "w", docs)
    # D keeps G1 and ADDS another approved entity with the same name and another key
    two = GAMMA_D + "  - key: AUD-DS-G3\n    kind: dataset\n    name: Гамма\n"
    res = ok(impact(c, D, doc(D, "# Цель\n\nНабор Гамма описан здесь, и ещё один.\n", extra=two)))
    listed = docs_of(res)
    assert "AUD-ENT-003" in listed and listed["AUD-ENT-003"]["label"] == "may_require_review"
    assert "неоднозначной" in listed["AUD-ENT-003"]["why"]


def test_extra_deprecation_and_self_reference(make_client, tmp_path):
    c, _ = world(make_client, tmp_path, "w", base_corpus())
    base = rev(c, D)
    dep = ok(impact(c, D, d_text(status="deprecated"), base=base, depth=2))
    first = {i: it for i, it in docs_of(dep, depth=1).items()}
    assert all(it["label"] == "may_require_review" for i, it in first.items() if i != "AUD-LNK-004"), first


def test_extra_a_self_reference_is_not_reported_as_hidden_or_missing(make_client, tmp_path):
    c, _ = world(make_client, tmp_path, "w", base_corpus())
    res = ok(impact(c, D, d_text(extra="related_ids: [AUD-TGT-001]\n")))
    added = [ch for ch in res["changes"] if ch["kind"] == "link_added"]
    print("SELF_REF", [(ch["target_id"], ch["target_found"], ch["note"]) for ch in added])
    assert added and added[0]["target_id"] == D
    # the target is the visible document itself: «не найден среди доступных» is false
    assert added[0]["note"] != "не найден среди доступных", added[0]


def test_extra_a_case_only_id_change_is_said_not_hidden(make_client, tmp_path):
    """The proposed text writes the id in another case. The preview accepts it (ids are case-insensitive) — then the
    answer must still name the document by its stored id, or report the id change; it must not silently adopt it."""
    c, _ = world(make_client, tmp_path, "w", base_corpus())
    res = ok(impact(c, D, d_proposed().replace(f"id: {D}", f"id: {D.lower()}")))
    id_rows = [ch for ch in res["changes"] if ch["kind"] == "field_changed" and ch["field"] == "id"]
    print("CASE_ONLY_ID", res["document_id"], id_rows)
    assert res["document_id"] == D or id_rows, res["document_id"]
