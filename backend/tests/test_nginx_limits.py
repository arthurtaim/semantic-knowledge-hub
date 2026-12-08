"""The UI container's nginx (frontend/nginx.conf, also the stand) must let a bulk import through: the M8 upload
route needs the app's own upload limit, while every other route keeps the small default body size."""

from __future__ import annotations

import re
from pathlib import Path

from app.config import Settings

NGINX = Path(__file__).resolve().parents[2] / "frontend" / "nginx.conf"


def _mb(value: str) -> float:
    number, unit = re.fullmatch(r"(\d+)([kKmM]?)", value).groups()  # type: ignore[union-attr]
    return int(number) / 1024 if unit in ("k", "K") else float(number)


def test_the_bulk_import_upload_fits_through_nginx_and_nothing_else_grows() -> None:
    text = NGINX.read_text(encoding="utf-8")
    block = re.search(r"location = /api/onboarding/batches \{(.*?)\n    \}", text, re.S)
    assert block, "an exact location for the M8 upload route"
    body = block.group(1)
    limit = re.search(r"client_max_body_size (\w+);", body)
    assert limit and _mb(limit.group(1)) > Settings().onboarding_upload_mb  # + multipart overhead
    assert "proxy_pass $skh_backend;" in body and "proxy_set_header Host $host;" in body
    server_default = re.search(r"\n    client_max_body_size (\w+);", text)
    assert server_default and _mb(server_default.group(1)) <= 1


def test_the_backend_is_resolved_per_request_so_the_ui_survives_backend_restarts() -> None:
    """D4 (found on the local GitLab staging): `proxy_pass http://backend:8000` is resolved once, when nginx
    loads its config. A backend that is not in Docker's DNS at that moment (starting, restarting, recreated)
    makes nginx exit with `host not found in upstream "backend"`, and a recreated backend's new IP is never
    picked up. The upstream must be a variable resolved through Docker's embedded DNS with a short TTL."""
    text = re.sub(r"#[^\n]*", "", NGINX.read_text(encoding="utf-8"))  # directives only, not comments
    resolver = re.search(r"\n    resolver (\S+) valid=(\d+)s ipv6=off;", text)
    assert resolver and resolver.group(1) == "127.0.0.11" and int(resolver.group(2)) <= 30
    assert re.search(r"\n    set \$skh_backend http://backend:8000;", text)
    passes = re.findall(r"proxy_pass ([^;]+);", text)
    assert passes and set(passes) == {"$skh_backend"}, passes


def test_a_dictated_question_fits_through_nginx_without_a_temporary_file() -> None:
    """Voice dictation (docs/SPEECH_TO_TEXT.md): the transcription route takes up to STT_MAX_AUDIO_BYTES (10 MB) plus
    the multipart overhead; nginx streams it to the backend (`proxy_request_buffering off`), so no client-body temp
    file is written on the way."""
    text = NGINX.read_text(encoding="utf-8")
    block = re.search(r"location = /api/assistant/transcribe \{(.*?)\n    \}", text, re.S)
    assert block, "an exact location for the transcription route"
    body = block.group(1)
    limit = re.search(r"client_max_body_size (\w+);", body)
    assert limit and _mb(limit.group(1)) * 1024 * 1024 > Settings().stt_max_audio_bytes + 64 * 1024
    assert "proxy_request_buffering off;" in body
    assert "proxy_pass $skh_backend;" in body and "proxy_set_header Host $host;" in body


def test_the_page_may_ask_for_its_own_microphone_and_nothing_else() -> None:
    """The browser blocks getUserMedia when Permissions-Policy says `microphone=()`. Dictation needs `microphone=(self)`
    — the page's own origin only (the browser still asks the person); camera and geolocation stay off."""
    policy = re.search(r'add_header Permissions-Policy "([^"]+)" always;', NGINX.read_text(encoding="utf-8"))
    assert policy
    features = dict(item.strip().split("=", 1) for item in policy.group(1).split(","))
    assert features == {"camera": "()", "microphone": "(self)", "geolocation": "()"}
