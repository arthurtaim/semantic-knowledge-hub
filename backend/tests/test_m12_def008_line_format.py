"""DEF-M12-008: a proposal commits the text in the line-ending layout and with the BOM of the file it changes, so the
GitLab diff is the diff SKH shows. SKH's own comparisons (the shown diff, «no changes», the merged-text check) stay
normalized. Synthetic documents only; GitLab is the in-process TEST DOUBLE."""

from __future__ import annotations

import difflib
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.domain.frontmatter_edit import set_frontmatter_value
from app.domain.line_endings import BOM, match_line_format
from tests.conftest import TEST_TODAY, make_doc
from tests.support.gitlab_env import BASE_URL, Env

NEW = TEST_TODAY.isoformat()
REASON = "Перечитал документ целиком, расхождений нет."
LF = make_doc("TEST-DEF008", extra="importance: t2\ncustom_key: x   # комментарий\n")
OLD_LINE = "reviewed_at: 2026-11-01"
NEW_LINE = f"reviewed_at: {NEW}"


def _mixed(text: str) -> str:
    """Every other line ends with CRLF, the others with LF; the reviewed_at line keeps CRLF."""
    lines = text.split("\n")
    out = []
    for number, line in enumerate(lines[:-1]):
        out.append(line + ("\r\n" if number % 2 == 0 or line.startswith("reviewed_at") else "\n"))
    return "".join(out) + lines[-1]


VARIANTS = {
    "lf": LF,
    "crlf": LF.replace("\n", "\r\n"),
    "bom": BOM + LF,
    "bom_crlf": BOM + LF.replace("\n", "\r\n"),
    "mixed": _mixed(LF),
    "cr": LF.replace("\n", "\r"),
}


def _byte_changed_lines(before: str, after: str) -> list[tuple[str, str]]:
    """The lines that differ byte-wise (line endings included), as GitLab's diff sees them."""
    old, new = before.splitlines(keepends=True), after.splitlines(keepends=True)
    return [
        (line[:1], line[1:])
        for line in difflib.unified_diff(old, new, n=0)
        if line[:1] in "+-" and not line.startswith(("+++", "---"))
    ]


# --- the helper ---------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("name", sorted(VARIANTS))
def test_a_one_line_edit_keeps_every_other_byte(name: str) -> None:
    base = VARIANTS[name]
    edited_lf = base.replace("\r\n", "\n").replace("\r", "\n").lstrip(BOM).replace(OLD_LINE, NEW_LINE)
    assert match_line_format(base, edited_lf) == base.replace(OLD_LINE, NEW_LINE)


def test_lf_only_text_is_the_normalized_text_as_before() -> None:
    assert match_line_format("a\nb\n", "a\r\nc\r\n") == "a\nc\n"
    assert match_line_format("", "x\r\ny") == "x\ny"


def test_a_bom_is_restored_never_removed() -> None:
    assert match_line_format(BOM + "a\n", "a\nb\n") == BOM + "a\nb\n"
    assert match_line_format(BOM + "a\n", BOM + "a\nb\n") == BOM + "a\nb\n"
    assert match_line_format("a\n", BOM + "a\n") == BOM + "a\n"  # the person's own BOM stays


def test_inserted_lines_take_the_prevailing_ending_and_replaced_lines_keep_theirs() -> None:
    base = "a\r\nb\nc\r\nd\r\n"  # mixed, CRLF prevails
    assert (
        match_line_format(base, "a\nB\nnew\nc\nd\n") == "a\r\nB\r\nnew\r\nc\r\nd\r\n"
    )  # b → two lines: CRLF
    assert match_line_format(base, "a\nB\nc\nd\n") == "a\r\nB\nc\r\nd\r\n"  # one for one: b's own LF
    assert match_line_format(base, "a\nb\nc\n") == "a\r\nb\nc\r\n"  # a removed line takes its ending along


def test_a_last_line_without_a_newline_stays_without_one() -> None:
    assert match_line_format("a\r\nb", "a\nB") == "a\r\nB"
    assert match_line_format("a\r\nb", "a\nb\nc") == "a\r\nb\r\nc"


@pytest.mark.parametrize("name", sorted(VARIANTS))
def test_set_frontmatter_value_changes_only_the_key_line_in_every_layout(name: str) -> None:
    base = VARIANTS[name]
    assert set_frontmatter_value(base, "reviewed_at", TEST_TODAY) == base.replace(OLD_LINE, NEW_LINE)
    assert set_frontmatter_value(base, "importance", "t3") == base.replace("importance: t2", "importance: t3")
    assert set_frontmatter_value(base, "importance", "t2") == base  # no change: the very same bytes


# --- the proposal path (local) --------------------------------------------------------------------------------------
def _seed(workspace: Any, text: str) -> None:
    (workspace / "TEST-DEF008.md").write_bytes(text.encode("utf-8"))


def _confirm(client: TestClient, doc_id: str = "TEST-DEF008") -> Any:
    doc = client.get(f"/api/documents/{doc_id}").json()
    return client.post(
        f"/api/documents/{doc_id}/freshness/confirm",
        json={
            "base_revision": doc["revision"],
            "policy_version": doc["freshness"]["policy_version"],
            "reviewed_at": NEW,
            "reason": REASON,
        },
    )


@pytest.mark.parametrize("name", sorted(VARIANTS))
def test_confirmation_commits_the_original_layout_and_shows_the_same_one_line_diff(
    client_factory: Any, workspace: Any, name: str
) -> None:
    base = VARIANTS[name]
    _seed(workspace, base)
    client = client_factory()
    response = _confirm(client)
    assert response.status_code == 201, response.text
    proposal = response.json()
    assert proposal["base_content"] == base
    assert proposal["proposed_content"] == base.replace(OLD_LINE, NEW_LINE)
    assert (proposal["additions"], proposal["deletions"]) == (1, 1)
    shown = [(line["kind"], line["text"]) for line in proposal["diff"]["lines"] if line["kind"] != "context"]
    assert [kind for kind, _ in shown if kind != "hunk"] == ["remove", "add"]
    assert (
        len(_byte_changed_lines(base, proposal["proposed_content"])) == 2
    )  # the real diff: the same one line
    assert not [i for i in proposal["validation"] if i["severity"] == "error"], proposal["validation"]


@pytest.mark.parametrize("name", ["crlf", "bom_crlf", "mixed"])
def test_importance_change_keeps_the_layout(client_factory: Any, workspace: Any, name: str) -> None:
    base = VARIANTS[name]
    _seed(workspace, base)
    client = client_factory()
    doc = client.get("/api/documents/TEST-DEF008").json()
    response = client.post(
        "/api/documents/TEST-DEF008/importance",
        json={"importance": "t3", "reason": "Синтетическая смена уровня.", "base_revision": doc["revision"]},
    )
    assert response.status_code == 201, response.text
    assert response.json()["proposed_content"] == base.replace("importance: t2", "importance: t3")


def test_an_ordinary_draft_of_a_crlf_document_keeps_crlf_when_created_and_saved(
    client_factory: Any, workspace: Any
) -> None:
    """The editor sends `\\n` (a browser textarea does): the committed text is still the file's CRLF + BOM."""
    base = VARIANTS["bom_crlf"]
    _seed(workspace, base)
    client = client_factory()
    doc = client.get("/api/documents/TEST-DEF008").json()
    assert doc["raw"] == base
    edited = base.lstrip(BOM).replace("\r\n", "\n").replace("Содержимое", "Новое содержимое")
    created = client.post(
        "/api/drafts",
        json={
            "document_id": "TEST-DEF008",
            "base_revision": doc["revision"],
            "proposed_content": edited,
            "reason": "Синтетическая правка текста",
        },
    )
    assert created.status_code == 201, created.text
    draft = created.json()
    assert draft["proposed_content"] == base.replace("Содержимое", "Новое содержимое")
    assert (draft["additions"], draft["deletions"]) == (1, 1)
    again = edited.replace("Новое содержимое", "Другое содержимое") + "Ещё строка.\n"
    saved = client.put(
        f"/api/drafts/{draft['id']}",
        json={"expected_version": draft["edit_version"], "proposed_content": again},
    )
    assert saved.status_code == 200, saved.text
    assert (
        saved.json()["proposed_content"]
        == base.replace("Содержимое", "Другое содержимое") + "Ещё строка.\r\n"
    )
    assert (saved.json()["additions"], saved.json()["deletions"]) == (2, 1)


def test_an_unchanged_crlf_text_sent_with_lf_is_still_no_change(client_factory: Any, workspace: Any) -> None:
    base = VARIANTS["crlf"]
    _seed(workspace, base)
    client = client_factory()
    doc = client.get("/api/documents/TEST-DEF008").json()
    created = client.post(
        "/api/drafts",
        json={
            "document_id": "TEST-DEF008",
            "base_revision": doc["revision"],
            "proposed_content": base.replace("\r\n", "\n"),
            "reason": "Синтетическая правка без изменений",
        },
    )
    assert created.status_code == 201, created.text
    assert any(i["code"] == "no_changes" for i in created.json()["validation"])


# --- GitLab test double: the MR branch differs from main in exactly the one line --------------------------------------
GL_DOC = "TEST-DEF008-GL"
GL_PATH = f"docs/{GL_DOC}.md"


def _gl_seed(env: Env, text: str) -> None:
    mock = TestClient(env.mock, base_url=BASE_URL)
    response = mock.post(
        "/__mock__/commit",
        json={"branch": "main", "path": GL_PATH, "content": text, "message": "seed synthetic doc"},
    )
    assert response.status_code == 200, response.text
    assert env.client.post("/api/index/sync").status_code == 200


@pytest.mark.parametrize("name", ["crlf", "bom_crlf", "mixed"])
def test_gitlab_mr_changes_exactly_the_one_line_and_the_merge_is_attributed(gitlab: Env, name: str) -> None:
    base = VARIANTS[name].replace("TEST-DEF008", GL_DOC)
    _gl_seed(gitlab, base)
    response = _confirm(gitlab.client, GL_DOC)
    assert response.status_code == 201, response.text
    proposal = response.json()
    gitlab.ready(proposal["id"])
    submitted = gitlab.submit(proposal["id"]).json()
    assert submitted["status"] == "submitted_to_gitlab", submitted
    on_branch = gitlab.state.commits[gitlab.state.branches[submitted["branch_name"]]].files[GL_PATH]
    assert on_branch == base.replace(OLD_LINE, NEW_LINE)
    assert len(_byte_changed_lines(base, on_branch)) == 2
    iid = int(submitted["merge_request"]["iid"])
    assert (
        TestClient(gitlab.mock, base_url=BASE_URL).post(f"/__mock__/merge-requests/{iid}/merge").status_code
        == 200
    )
    merged = gitlab.client.post(f"/api/drafts/{proposal['id']}/refresh-status").json()
    assert merged["status"] == "merged" and merged["merged_revision"]  # the merged text is the draft's text
    assert gitlab.doc(GL_DOC)["reviewed_at"] == NEW
