"""Root cause of G5-F1 without the G5 endpoint (runs on every phase tree): `_sync_after_merge` records as the MR's
`merged_revision` whatever revision the file has at refresh time when its text equals the proposal — also a direct
commit that GitLab says is NOT part of the MR. Then `merged_approvals` approves that revision."""

from __future__ import annotations

from audit_fx import doc
from g5_helpers import merge_mr, mr_commit_shas, mr_of, propose, put_file, refresh, seed, submit
from tests.support.gitlab_env import Env

BASE = "# Документ\n\nСинтетический текст аудитора.\n"


def test_rootcause_recorded_merged_revision_must_belong_to_the_mr(gitlab: Env) -> None:
    seed(gitlab, "AUD-G5-RC", BASE)
    text = doc("AUD-G5-RC", BASE + "\nТекст открытого MR.\n")
    d = propose(gitlab, "AUD-G5-RC", text)
    submit(gitlab, d["id"])
    iid = mr_of(gitlab, d["id"])["iid"]
    direct = put_file(gitlab, "docs/AUD-G5-RC.md", text, message="same text pushed directly while MR is open")
    merge_mr(gitlab, iid)
    det = refresh(gitlab, d["id"])
    container = gitlab.client.app.state.container
    user = container.identity.resolve(None) if container.identity else None
    if user is None:
        from app.api.deps import get_user  # noqa: F401  (demo operator)
        from app.domain.models import UserContext
        user = UserContext(user_id=d["author"], display_name=d["author"], roles=[], is_demo=True)
    approvals = gitlab.client.portal.call(container.proposals.merged_approvals, user, [("AUD-G5-RC", direct)])
    print("ROOTCAUSE merged_revision==direct:", det.get("merged_revision") == direct, "approved:", bool(approvals))
    assert direct not in mr_commit_shas(gitlab, iid)
    assert det.get("merged_revision") != direct
    assert approvals == {}
