"""DEF-06 (file name path, from the security review): a likely secret in a staged file NAME gets the same blocking
`secret_detected` diagnostic as one in the text — it is never sent to a model and never becomes a draft title."""

from __future__ import annotations

from fastapi.testclient import TestClient

from tests.test_onboarding import batch_of, by_path

SECRET_NAME = "report-" + "AKIA" + "SYNTHETICFAKE000" + ".md"  # synthetic, assembled at runtime


def test_a_secret_in_the_file_name_blocks_the_file(client: TestClient) -> None:
    batch = batch_of(
        client, {SECRET_NAME: "# Отчёт\n\nОбычный синтетический текст.\n", "ok.md": "# Ок\n\nТекст.\n"}
    )
    items = by_path(batch)
    bad = items[SECRET_NAME]
    detail = client.get(f"/api/onboarding/batches/{batch['batch_id']}/items/{bad['item_id']}").json()
    codes = {d["code"] for d in detail["diagnostics"]}
    assert "secret_detected" in codes
    assert "AKIA" not in str([d["message"] for d in detail["diagnostics"]])  # kinds only, never the value
    assert "secret_detected" not in {
        d["code"]
        for d in client.get(
            f"/api/onboarding/batches/{batch['batch_id']}/items/{items['ok.md']['item_id']}"
        ).json()["diagnostics"]
    }
