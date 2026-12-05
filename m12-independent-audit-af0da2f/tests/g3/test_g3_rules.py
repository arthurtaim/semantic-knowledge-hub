"""G3 audit — deterministic rules (A-G3-01, A-G3-06/07/08 rule side, flag OFF, A-CROSS-03 rule side).
Tests assert the CORRECT behaviour unless named test_repro_* (those assert the observed defective behaviour)."""

from __future__ import annotations

from pathlib import Path

from audit_fx import doc, sqlite_dump, tree_hash
from g3_fx import install_spy, of, record_global_ai, review, run_doc
from tests.conftest import write_doc

DAILY = "Набор DATASET-AUD обновляется ежедневно."


def _partner(ws: Path, status: str = "approved", body: str = DAILY, doc_id: str = "AUD-P-1") -> None:
    write_doc(ws, f"{doc_id}.md", doc(doc_id, f"# Партнёр\n\n{body}\n", status=status))


def _subject(ws: Path, body: str, extra: str = "related_ids: [AUD-P-1]\n", doc_id: str = "AUD-S-1") -> None:
    write_doc(ws, f"{doc_id}.md", doc(doc_id, f"# Проверяемый\n\n{body}\n", extra=extra))


def _contradictions(result: dict) -> list[dict]:
    return [f for f in of(result, "possible_contradiction") if f["origin"] == "rules"]


# --- A-G3-01: rules without a model; OFF clearly signalled ---------------------------------------------------------


def _rules_fixture(ws: Path) -> None:
    write_doc(ws, "AUD-DEP-1.md", doc("AUD-DEP-1", "# Старый\n\nСтарый порядок.\n", status="deprecated"))
    write_doc(
        ws,
        "AUD-SUCC-1.md",
        doc("AUD-SUCC-1", "# Новый\n\nНовый порядок.\n", extra="relations:\n  supersedes: [AUD-DEP-1]\n"),
    )
    _partner(ws)
    _subject(
        ws,
        "Ссылка на [[AUD-NOPE-1]] и на [[AUD-DEP-1]].\n\nНабор DATASET-AUD обновляется еженедельно.",
        extra="related_ids: [AUD-P-1, AUD-GONE-2]\n",
    )


def _assert_rules(result: dict) -> None:
    assert result["mode"] == "rules_only" and all(f["origin"] == "rules" for f in result["findings"])
    broken = of(result, "broken_reference")
    assert any("AUD-NOPE-1" in f["statement"] and "не найден среди доступных" in f["statement"] for f in broken)
    assert any("AUD-GONE-2" in f["statement"] for f in broken)
    stale = of(result, "stale_evidence")
    assert stale and "AUD-DEP-1" in stale[0]["statement"] and "AUD-SUCC-1" in stale[0]["statement"]
    c = _contradictions(result)
    assert len(c) == 1 and c[0]["severity"] == "warning" and not c[0]["hypothesis"]
    assert {e["document_id"] for e in c[0]["evidence"]} == {"AUD-S-1", "AUD-P-1"}
    assert all(e["quote"] and e["verified_quote"] for e in c[0]["evidence"])
    assert result["changes_written"] == 0 and result["approved_documents_modified"] == 0


def test_a_g3_01_rules_with_mock_provider_and_off_is_signalled(make_client, workspace):
    _rules_fixture(workspace)
    c = make_client()
    called = record_global_ai(c)
    st = c.get("/api/documents/AUD-S-1/quality-review").json()
    assert st["model"]["available"] is False and st["modes"] == ["rules"] and st["model"]["reason"]
    assert "QUALITY_REVIEW_MODEL_ENABLED" in st["model"]["reason"]
    res = review(c, "AUD-S-1", mode="ai")
    _assert_rules(res)
    assert res["requested_mode"] == "ai" and res["degraded"] is True and res["degradation"] == "model_unavailable"
    assert res["model_id"] is None and res["prompt_version"] is None
    assert any("Модель не использовалась" in w for w in res["warnings"])
    assert called == []


def test_a_g3_01_rules_with_disabled_provider_and_model_switch_on(make_client, workspace):
    _rules_fixture(workspace)
    for provider in ("disabled", "mock"):
        c = make_client(ai_provider=provider, quality_review_model_enabled=True)
        called = record_global_ai(c)
        st = c.get("/api/documents/AUD-S-1/quality-review").json()
        assert st["model"]["available"] is False and st["modes"] == ["rules"]
        assert provider in st["model"]["reason"]
        res = review(c, "AUD-S-1", mode="ai")
        _assert_rules(res)
        assert res["degradation"] == "model_unavailable" and res["degraded"] is True
        assert called == []


# --- flag OFF ----------------------------------------------------------------------------------------------------------


def test_flag_off_is_503_and_no_review_rows(make_client, workspace, settings_factory):
    _rules_fixture(workspace)
    c = make_client(quality_review_enabled=False)
    spy = install_spy(c)
    rev = c.get("/api/documents/AUD-S-1").json()["revision"]
    db = Path(c.app.state.container.settings.app_state_file)
    before = sqlite_dump(db)
    kb = tree_hash(workspace)
    for method, url, body in (
        ("get", "/api/documents/AUD-S-1/quality-review", None),
        ("post", "/api/documents/AUD-S-1/quality-review", {"base_revision": rev, "mode": "ai"}),
        ("get", "/api/drafts/x/quality-review", None),
        ("post", "/api/drafts/x/quality-review", {}),
        ("post", "/api/quality-reviews/r/findings/f/decision", {"decision": "confirmed"}),
    ):
        r = getattr(c, method)(url, json=body) if body is not None else getattr(c, method)(url)
        assert r.status_code == 503, (url, r.status_code, r.text)
        assert r.json()["code"] == "feature_disabled"
    assert sqlite_dump(db) == before and tree_hash(workspace) == kb and spy.calls == []
    assert c.get("/api/session").json()["features"]["quality_review"] is False


def test_flag_off_creates_no_quality_tables(make_client, workspace):
    """Spec §6: QUALITY_REVIEW_ENABLED=false — «ничего не пишется». The tables are created at startup regardless."""
    import sqlite3

    c = make_client(quality_review_enabled=False)
    db = Path(c.app.state.container.settings.app_state_file)
    con = sqlite3.connect(db)
    names = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    con.close()
    assert "quality_reviews" not in names and "quality_finding_decisions" not in names, names


# --- A-G3-06: negation (rule side) -------------------------------------------------------------------------------------


def test_a_g3_06_rule_plain_negations_suppress(make_client, workspace):
    _partner(workspace)
    for i, sentence in enumerate(
        (
            "Набор DATASET-AUD не обновляется еженедельно.",
            "Набор DATASET-AUD никогда не обновляется еженедельно.",
            "Модуль ничего не пишет в DATASET-AUD еженедельно.",
            "Неверно, что набор DATASET-AUD обновляется еженедельно.",
            "Неверно: набор DATASET-AUD обновляется еженедельно.",
        )
    ):
        _subject(workspace, sentence, doc_id=f"AUD-S-{i + 10}")
    c = make_client()
    for i in range(5):
        res = review(c, f"AUD-S-{i + 10}")
        assert _contradictions(res) == [], (i, res["findings"])
        assert any("отрицание" in n for n in res["notes"]), res["notes"]


def test_a_g3_06_rule_negation_on_previous_line_of_same_sentence(make_client, workspace):
    """A hard-wrapped Markdown paragraph: the negation is on line 1, the subject + frequency on line 2 of ONE sentence."""
    _partner(workspace)
    _subject(workspace, "Неверно, что набор\nDATASET-AUD обновляется еженедельно.")
    c = make_client()
    res = review(c, "AUD-S-1")
    assert _contradictions(res) == [], [f["evidence"] for f in _contradictions(res)]


def test_a_g3_06_rule_negation_before_abbreviation(make_client, workspace):
    """«см.», «т.е.», «и т.д.» followed by a capitalised key cut the sentence in split_sentences."""
    _partner(workspace)
    bodies = (
        "Никогда не считайте, что витрина (см. DATASET-AUD) обновляется еженедельно.",
        "Неверно, что витрина, т.е. DATASET-AUD, обновляется еженедельно.",
        "Не утверждается, что отчёты, выгрузки и т.д. DATASET-AUD обновляются еженедельно.",
    )
    for i, body in enumerate(bodies):
        _subject(workspace, body, doc_id=f"AUD-S-{i + 20}")
    c = make_client()
    bad = {}
    for i in range(len(bodies)):
        res = review(c, f"AUD-S-{i + 20}")
        if _contradictions(res):
            bad[bodies[i]] = [e["quote"] for e in _contradictions(res)[0]["evidence"]]
    assert bad == {}, bad


def test_a_g3_06_rule_negation_on_previous_line_of_list_item(make_client, workspace):
    _partner(workspace)
    _subject(workspace, "- Неверно, что набор\n  DATASET-AUD обновляется еженедельно.")
    c = make_client()
    res = review(c, "AUD-S-1")
    assert _contradictions(res) == [], [f["evidence"] for f in _contradictions(res)]


# --- A-G3-07: conditional (rule side) ----------------------------------------------------------------------------------


def test_a_g3_07_rule_conditionals_are_hypotheses(make_client, workspace):
    _partner(workspace)
    bodies = (
        "Если витрина недоступна, DATASET-AUD обновляется еженедельно.",
        "При условии согласования DATASET-AUD обновляется еженедельно.",
        "В случае сбоя DATASET-AUD обновляется еженедельно.",
    )
    for i, body in enumerate(bodies):
        _subject(workspace, body, doc_id=f"AUD-S-{i + 30}")
    c = make_client()
    for i in range(len(bodies)):
        res = review(c, f"AUD-S-{i + 30}")
        cs = _contradictions(res)
        assert len(cs) == 1 and cs[0]["hypothesis"] is True and cs[0]["severity"] == "suggestion", (bodies[i], cs)
        assert cs[0]["statement"].startswith("Гипотеза")


def test_a_g3_07_rule_conditional_on_previous_line(make_client, workspace):
    _partner(workspace)
    _subject(workspace, "Если витрина недоступна, то\nDATASET-AUD обновляется еженедельно.")
    c = make_client()
    cs = _contradictions(review(c, "AUD-S-1"))
    assert len(cs) == 1 and cs[0]["hypothesis"] is True and cs[0]["severity"] == "suggestion", cs


def test_a_g3_07_rule_conditional_before_abbreviation(make_client, workspace):
    _partner(workspace)
    _subject(workspace, "Если витрина (см. DATASET-AUD) недоступна, она обновляется еженедельно.")
    c = make_client()
    cs = _contradictions(review(c, "AUD-S-1"))
    assert all(f["hypothesis"] for f in cs), [(f["hypothesis"], f["evidence"][0]["quote"]) for f in cs]


# --- A-G3-08: frequency mismatch preconditions ----------------------------------------------------------------------


def test_a_g3_08_partner_must_be_approved_visible_and_linked(make_client, workspace):
    from audit_fx import as_reader

    for st in ("draft", "in_review", "deprecated"):
        _partner(workspace, status=st, doc_id=f"AUD-P-{st.upper().replace('_', '')}")
    _partner(workspace, doc_id="AUD-P-HIDDEN")
    _partner(workspace, doc_id="AUD-P-UNLINKED")
    _subject(
        workspace,
        "Набор DATASET-AUD обновляется еженедельно.",
        extra="related_ids: [AUD-P-DRAFT, AUD-P-INREVIEW, AUD-P-DEPRECATED, AUD-P-HIDDEN]\n",
    )
    c = make_client()
    as_reader(c, "aud-u1", {"AUD-P-HIDDEN"})
    res = review(c, "AUD-S-1")
    assert _contradictions(res) == [], _contradictions(res)
    # the hidden partner reads exactly like a missing one: its id is echoed from the subject's own related_ids, its
    # title / text never appear
    assert "Документ AUD-P-HIDDEN" not in str(res) and DAILY not in str(res)
    hidden = [f for f in of(res, "broken_reference") if "AUD-P-HIDDEN" in f["statement"]]
    assert hidden and "не найден среди доступных" in hidden[0]["statement"]


def test_a_g3_08_different_subjects_and_same_frequency_other_units(make_client, workspace):
    _partner(workspace, body="Набор DATASET-AUD обновляется раз в сутки. Набор DATASET-OTHER обновляется ежедневно.")
    _subject(
        workspace,
        "Набор DATASET-AUD обновляется каждый день.\n\nНабор DATASET-THIRD обновляется еженедельно.",
    )
    c = make_client()
    assert _contradictions(review(c, "AUD-S-1")) == []


def test_a_g3_08_reverse_link_and_one_quote_each(make_client, workspace):
    """The partner links TO the subject (reverse direction) — still compared; each finding carries exactly 2 quotes
    that literally occur in each document."""
    write_doc(
        workspace,
        "AUD-P-1.md",
        doc("AUD-P-1", f"# Партнёр\n\n{DAILY}\n", extra="related_ids: [AUD-S-1]\n"),
    )
    _subject(workspace, "Набор DATASET-AUD обновляется еженедельно.", extra="")
    c = make_client()
    res = review(c, "AUD-S-1")
    cs = _contradictions(res)
    assert len(cs) == 1 and len(cs[0]["evidence"]) == 2
    for e in cs[0]["evidence"]:
        raw = c.get(f"/api/documents/{e['document_id']}").json()["raw"]
        assert e["quote"] in raw and e["revision"] == c.get(f"/api/documents/{e['document_id']}").json()["revision"]


def test_a_g3_08_scope_document_reads_no_linked(make_client, workspace):
    _partner(workspace)
    _subject(workspace, "Набор DATASET-AUD обновляется еженедельно.")
    c = make_client()
    res = review(c, "AUD-S-1", scope="document")
    assert _contradictions(res) == [] and any("Только документ" in n for n in res["notes"])


# --- A-CROSS-03: skh-table blocks (rule side) --------------------------------------------------------------------------

SKH_TABLE = (
    "```skh-table\n"
    '{"schema":"skh-table/1","rows":2,"columns":2,"cells":[\n'
    '{"id":"m1","r":0,"c":0,"rowspan":1,"colspan":2,"header":true,"text":"Сводка выгрузки","merged_from":['
    '{"id":"h1","r":0,"c":0,"rowspan":1,"colspan":1,"header":true,"text":"Сводка"},'
    '{"id":"h2","r":0,"c":1,"rowspan":1,"colspan":1,"header":true,"text":"выгрузки"}]},\n'
    '{"id":"a","r":1,"c":0,"rowspan":1,"colspan":1,"text":"Набор DATASET-AUD обновляется еженедельно"},\n'
    '{"id":"b","r":1,"c":1,"rowspan":1,"colspan":1,"text":"Требует уточнения"}\n'
    "]}\n```\n"
)


def test_a_cross_03_rule_findings_never_quote_table_json(make_client, workspace):
    _partner(workspace)
    _subject(workspace, "## Таблица\n\n" + SKH_TABLE + "\n[[AUD-NOPE-9]] ссылка.\n")
    c = make_client()
    res = review(c, "AUD-S-1")
    for f in res["findings"]:
        for e in f["evidence"]:
            q = e.get("quote") or ""
            for key in ("merged_from", "rowspan", "colspan", '"schema"', "skh-table/1", '"id"'):
                assert key not in q, (f["category"], q)
    assert of(res, "broken_reference")


def test_a_cross_03_rule_placeholder_in_skh_table_cell_is_seen_like_in_gfm_table(make_client, workspace):
    """Cell text is document content (G4 indexes it). A «Требует уточнения» placeholder in a GFM table cell is
    reported; the same placeholder in a skh-table cell is not (every fenced line is blanked by `_lines`)."""
    _subject(workspace, "## Таблица\n\n| Поле | Значение |\n|---|---|\n| Ключ | Требует уточнения |\n", doc_id="AUD-S-2")
    _subject(workspace, "## Таблица\n\n" + SKH_TABLE)
    c = make_client()
    gfm = review(c, "AUD-S-2")
    skh = review(c, "AUD-S-1")
    seen = {
        "gfm": any(f.get("code") == "unresolved_placeholder" for f in gfm["findings"]),
        "skh": any(f.get("code") == "unresolved_placeholder" for f in skh["findings"]),
    }
    assert seen == {"gfm": True, "skh": True}, seen


def test_a_g3_01_no_model_call_in_rules_mode_even_when_model_enabled(make_client, workspace):
    _rules_fixture(workspace)
    c = make_client(quality_review_model_enabled=True)
    spy = install_spy(c)
    res = run_doc(c, "AUD-S-1", mode="rules")
    assert res.status_code == 200 and res.json()["mode"] == "rules_only" and spy.calls == []
