"""Semantic import: the batch's AI analysis as a background run (docs/KNOWLEDGE_ONBOARDING.md «Семантический импорт»).

    start  → profiles: ONE model call per unique eligible file without a current profile (bounded concurrency, the
             batch budget ONBOARDING_AI_ITEMS counts files with a successful analysis — a re-analysis takes no new
             place), then the batch review: bounded groups of compact profiles (≤ ONBOARDING_BATCH_REVIEW_CALLS
             calls a run; an unchanged group is never sent again)
    pause  → no new call; the one in flight finishes and its result is kept («pausing» → «paused»)
    cancel → the same, the run ends «cancelled»; the profiles made so far stay
    a provider that cannot serve (limit, authorization, availability, busy) stops the run at once: «stopped» with the
    reason; the next start sends only what is left. Nothing is retried by itself.

The run lives in the event loop of the process (an `asyncio` task, as relationship discovery runs do); a restart
leaves a stored «running» row, shown as «interrupted» — a start continues it. No broker, no other service.
Every result is stored per file at once: a reload shows the real state.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from collections.abc import Iterable
from datetime import UTC, datetime
from itertools import combinations
from typing import TYPE_CHECKING, Any

from app.adapters.ai.base import AIProviderError, OnboardingBatchReviewRequest, OnboardingProfileRequest
from app.adapters.ai.onboarding_profile_protocol import parse_profile, parse_review
from app.domain.entities import PREDICATE_LABELS
from app.domain.models import DocType, UserContext
from app.domain.onboarding import AiRunOut, ItemDecisions
from app.domain.ru_dates import quote_in_text
from app.errors import ApiError
from app.services.onboarding.analysis import body_of, sensitive_kinds
from app.services.onboarding.profile import DOC_LINK_TYPES, fingerprint, verify_profile
from app.services.onboarding.suggest import STOP_CODES, _counters, failure_note, failure_reason

if TYPE_CHECKING:
    from app.services.onboarding.semantic import BatchSemantics
    from app.services.onboarding.service import OnboardingService

logger = logging.getLogger("skh.onboarding.run")

ACTIVE = ("running", "pausing")
GROUP_DOCS = 6  # documents in one batch-review call
HUB_DOCS = 2 * GROUP_DOCS  # an entity more files name than this links no pair by itself (it tells little)
MAX_REVIEW_GROUPS = 64  # groups planned per run (bounds the planning work; the call budget is far smaller)
REVIEW_VERSION = "skh-onboarding-review/1"


def _now() -> str:
    return datetime.now(UTC).isoformat()


def stop_reason(code: str) -> str:
    return (
        f"{failure_reason(code)} Анализ остановлен: следующие файлы модели не отправлялись, готовые профили "
        "сохранены. Продолжите позже — файлы с готовым профилем повторно не отправляются."
    )


def limit_reason(limit: int) -> str:
    return (
        f"Достигнут лимит анализа модели на пакет: {limit} документов (ONBOARDING_AI_ITEMS). Остальные файлы модели "
        "не отправлялись; повторный анализ уже обработанных файлов места в лимите не занимает."
    )


class SemanticRunner:
    def __init__(self, service: OnboardingService, *, concurrency: int = 1, review_calls: int = 6) -> None:
        self._service = service
        self.concurrency = max(1, concurrency)
        self.review_calls = max(0, review_calls)
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._requests: dict[str, str] = {}  # batch id → "pause" | "cancel" asked while running

    # --- availability and context ----------------------------------------------------------------------------
    @property
    def provider(self) -> Any:
        suggester = self._service.suggester
        return getattr(suggester, "provider", None) if suggester is not None else None

    @property
    def available(self) -> bool:
        return (
            bool(getattr(self.provider, "supports_onboarding_profiles", False)) and self._service.ai_items > 0
        )

    @property
    def model(self) -> str:
        provider = self.provider
        return str(getattr(provider, "model", None) or getattr(provider, "mode", "model"))

    def _templates(self) -> list[Any]:
        return [t for t in self._service.registry.active().values() if t.listed and t.status == "active"]

    def fingerprints(self, rows: Iterable[Any]) -> dict[str, str]:
        """Per file: what a CURRENT profile was made for (its bytes, the protocol, the model, the template set)."""
        model = self.model
        templates = [(t.id, t.doc_type.value, t.version) for t in self._templates()]
        return {row["id"]: fingerprint(row["checksum"], model, templates) for row in rows}

    def fingerprint_of(self, row: Any) -> str:
        return self.fingerprints([row])[row["id"]]

    def _running(self, batch_id: str) -> bool:
        task = self._tasks.get(batch_id)
        return task is not None and not task.done()

    # --- state -----------------------------------------------------------------------------------------------
    @staticmethod
    def eligible(row: Any) -> bool:
        """Files the analysis covers: parsed, text kept, not excluded by the person, no likely secret (the analysis
        flag; the text itself is checked again right before a call). Duplicates are never sent."""
        if row["parse_status"] not in ("parsed", "conflict") or row["content"] is None:
            return False
        a = json.loads(row["analysis_json"] or "{}")
        d = ItemDecisions.model_validate(json.loads(row["decisions_json"] or "{}"))
        return not (d.excluded or a.get("sensitive") or sensitive_kinds(row["path"]))

    def is_current(self, row: Any, ai: dict[str, Any], fp: str | None = None) -> bool:
        return (
            ai.get("state") == "done"
            and "profile" in ai
            and ai.get("fingerprint") == (fp or self.fingerprint_of(row))
        )

    def state(self, user: UserContext, batch_id: str) -> AiRunOut:
        self._service._batch_row(user, batch_id)
        return self.out(batch_id)

    def out(self, batch_id: str) -> AiRunOut:
        store = self._service.store
        run = store.run(batch_id)
        stats = json.loads(run["stats_json"]) if run is not None else {}
        state = run["state"] if run is not None else "idle"
        if run is not None and state in ACTIVE and not self._running(batch_id):  # restarted mid-run: say so
            state = "interrupted"
            store.put_run(batch_id, run["actor"], state=state, updated_at=_now())
        out = AiRunOut(
            mode=run["mode"] if run is not None else "basic",
            available=self.available,
            state=state,
            phase=run["phase"] if run is not None else "profiles",
            documents_limit=self._service.ai_items,
            batch_review_limit=self.review_calls,
            concurrency=self.concurrency,
            batch_review_calls=int(stats.get("review_calls", 0)),
            stop_code=stats.get("stop_code"),
            reason=stats.get("reason"),
            note=stats.get("note"),
            started_at=run["started_at"] if run is not None else None,
            updated_at=run["updated_at"] if run is not None else None,
            finished_at=run["finished_at"] if run is not None else None,
        )
        holders = 0
        rows = store.items(batch_id)
        fps = self.fingerprints(rows)
        for row in rows:
            ai = json.loads(row["ai_json"] or "{}")
            calls, failures = _counters(ai)
            out.calls += calls
            out.failures += failures
            out.retries += max(0, calls - 1)
            holders += int(ai.get("state") == "done")
            if not self.eligible(row):
                out.not_eligible += 1
                continue
            out.documents += 1
            if self.is_current(row, ai, fps[row["id"]]):
                out.done += 1
                continue
            if ai.get("state") == "done" and "profile" in ai:
                out.stale += 1
            if ai.get("state") == "failed" or ai.get("last_failed"):
                out.failed += 1
            else:
                out.pending += 1
        out.calls += out.batch_review_calls
        out.failures += int(stats.get("review_failures", 0))
        todo = out.pending + out.failed
        new_places = max(0, self._service.ai_items - holders)
        out.estimate_calls = min(todo, new_places + out.stale) + (
            self.review_calls if todo or out.done else 0
        )
        return out

    # --- actions ---------------------------------------------------------------------------------------------
    def prepare(self, user: UserContext, batch_id: str, mode: str) -> None:
        """At upload: the mode the person chose («ai» runs at once when a model is available)."""
        note = None
        if mode == "ai" and not self.available:
            note = "Модель недоступна: выполнен только базовый анализ (без смыслового профиля)."
        self._service.store.put_run(
            batch_id,
            user.user_id,
            mode=mode,
            updated_at=_now(),
            stats_json=json.dumps({"note": note} if note else {}),
        )

    async def act(
        self, user: UserContext, batch_id: str, action: str, item_ids: list[str] | None = None
    ) -> AiRunOut:
        self._service._open_batch(user, batch_id)
        store = self._service.store
        if action == "start":
            if not self.available:
                raise ApiError(
                    409,
                    "ai_unavailable",
                    "Модель недоступна: доступен только базовый анализ (без смыслового профиля).",
                )
            if self._running(batch_id):
                if self._requests.get(batch_id) == "pause":  # «continue» while pausing: keep going
                    self._requests.pop(batch_id, None)
                    store.put_run(batch_id, user.user_id, state="running", updated_at=_now())
                return self.out(batch_id)
            rows = {r["id"]: r for r in store.items(batch_id)}
            unknown = [i for i in item_ids or [] if i not in rows]
            if unknown:
                raise ApiError(
                    422, "item_unknown", "В выборе есть файлы не из этого пакета.", {"item_ids": unknown}
                )
            run = store.run(batch_id)
            stats = json.loads(run["stats_json"]) if run is not None else {}
            for key in ("stop_code", "reason", "note"):
                stats.pop(key, None)
            store.put_run(
                batch_id,
                user.user_id,
                mode="ai",
                state="running",
                phase="profiles",
                stats_json=json.dumps(stats),
                started_at=_now(),
                updated_at=_now(),
                finished_at=None,
            )
            self._requests.pop(batch_id, None)
            self._tasks[batch_id] = asyncio.create_task(self._run(user, batch_id, item_ids))
            return self.out(batch_id)
        if not self._running(batch_id):
            run = store.run(batch_id)
            if (
                action == "cancel"
                and run is not None
                and run["state"] in ("paused", "stopped", "interrupted")
            ):
                store.put_run(
                    batch_id, user.user_id, state="cancelled", updated_at=_now(), finished_at=_now()
                )
            return self.out(batch_id)
        self._requests[batch_id] = action
        store.put_run(
            batch_id, user.user_id, state="pausing" if action == "pause" else "running", updated_at=_now()
        )
        return self.out(batch_id)

    def batch_closed(self, batch_id: str) -> None:
        """The batch was cancelled or expired: the run stops before its next call."""
        if self._running(batch_id):
            self._requests[batch_id] = "cancel"

    # --- the run ---------------------------------------------------------------------------------------------
    async def _run(self, user: UserContext, batch_id: str, item_ids: list[str] | None) -> None:
        store = self._service.store
        stats: dict[str, Any] = {}
        try:
            stats = await self._profiles(user, batch_id, item_ids)
            if (
                not stats.get("stop_code")
                and batch_id not in self._requests
                and not self._service.is_closed(batch_id)
            ):
                store.put_run(batch_id, user.user_id, phase="batch_review", updated_at=_now())
                await self._review(user, batch_id, stats)
        except Exception:  # a bug must not leave the run «running» forever
            logger.exception("onboarding ai run failed batch=%s", batch_id)
            stats["stop_code"] = "internal_error"
            stats["reason"] = (
                "Анализ прерван внутренней ошибкой сервера: готовые профили сохранены, запустите снова."
            )
        finally:
            request = self._requests.pop(batch_id, None)
            run = store.run(batch_id)
            saved = json.loads(run["stats_json"]) if run is not None else {}
            saved.update({k: v for k, v in stats.items() if k in ("stop_code", "reason", "note")})
            if self._service.is_closed(batch_id) or request == "cancel":
                state, phase = "cancelled", run["phase"] if run is not None else "profiles"
            elif request == "pause":
                state, phase = "paused", run["phase"] if run is not None else "profiles"
            elif stats.get("stop_code"):
                state, phase = "stopped", run["phase"] if run is not None else "profiles"
            else:
                state, phase = "completed", "done"
            store.put_run(
                batch_id,
                user.user_id,
                state=state,
                phase=phase,
                stats_json=json.dumps(saved, ensure_ascii=False),
                updated_at=_now(),
                finished_at=_now(),
            )
            if not self._service.is_closed(batch_id):
                store.set_batch(batch_id, bump=True)  # the batch view changed: its revision moves
            logger.info(
                "onboarding ai run batch=%s state=%s stop=%s", batch_id, state, stats.get("stop_code") or "-"
            )

    def _stopping(self, batch_id: str, stats: dict[str, Any]) -> bool:
        return bool(stats.get("stop_code")) or batch_id in self._requests or self._service.is_closed(batch_id)

    async def _profiles(self, user: UserContext, batch_id: str, item_ids: list[str] | None) -> dict[str, Any]:
        service, store = self._service, self._service.store
        snapshot = await service.knowledge.snapshot(user)
        vocabulary = sorted({tag for d in snapshot.documents.values() for tag in d.tags})
        templates = self._templates()
        wanted = set(item_ids or [])
        rows = store.items(batch_id)
        fps = self.fingerprints(rows)
        holders = sum(1 for r in rows if json.loads(r["ai_json"] or "{}").get("state") == "done")
        queue: list[Any] = []
        for row in rows:
            if wanted and row["id"] not in wanted:
                continue
            if not self.eligible(row) or row["outcome_json"]:
                continue
            if self.is_current(row, json.loads(row["ai_json"] or "{}"), fps[row["id"]]):
                continue  # a current profile is never sent again
            queue.append(row)
        stats: dict[str, Any] = {}
        places = {"free": max(0, service.ai_items - holders)}
        limited: list[str] = []
        semaphore = asyncio.Semaphore(self.concurrency)

        async def one(row: Any) -> None:
            async with semaphore:
                if self._stopping(batch_id, stats):
                    return
                ai = json.loads((store.item(batch_id, row["id"]) or row)["ai_json"] or "{}")
                needs_place = ai.get("state") != "done"  # a re-analysis keeps its place in the budget
                if needs_place:
                    if places["free"] <= 0:
                        limited.append(row["id"])
                        return
                    places["free"] -= 1
                ok = await self._profile_one(batch_id, row, ai, templates, vocabulary, stats)
                if needs_place and not ok:
                    places["free"] += 1

        await asyncio.gather(*(one(row) for row in queue))
        if limited and not stats.get("stop_code"):
            stats["note"] = limit_reason(service.ai_items)
        return stats

    async def _profile_one(
        self,
        batch_id: str,
        row: Any,
        ai: dict[str, Any],
        templates: list[Any],
        vocabulary: list[str],
        stats: dict[str, Any],
    ) -> bool:
        store = self._service.store
        content: str = row["content"]
        if sensitive_kinds(content) or sensitive_kinds(row["path"]):  # DEF-06: never to a model
            return False
        calls, failures = _counters(ai)
        request = OnboardingProfileRequest(
            filename=row["path"].rsplit("/", 1)[-1],
            text=content,
            doc_types=tuple(t.value for t in DocType),
            templates=tuple((t.id, t.title, t.doc_type.value) for t in templates),
            tags=tuple(vocabulary),
        )
        try:
            reply = parse_profile(await self.provider.profile_onboarding(request))
        except AIProviderError as exc:
            if self._service.is_closed(batch_id):
                return False
            kept = {k: v for k, v in ai.items() if k not in ("code", "note", "last_failed")}
            store.set_ai(
                batch_id,
                row["id"],
                {
                    **kept,
                    "state": "done" if ai.get("state") == "done" else "failed",
                    "last_failed": True,
                    "code": exc.code,
                    "note": failure_note(exc.code),
                    "calls": calls + 1,
                    "failures": failures + 1,
                },
            )
            logger.info("onboarding ai profile failed batch=%s code=%s", batch_id, exc.code)
            if exc.code in STOP_CODES and not stats.get("stop_code"):
                stats["stop_code"], stats["reason"] = exc.code, stop_reason(exc.code)
            return False
        if self._service.is_closed(
            batch_id
        ):  # cancelled while the model answered: nothing of the file is kept
            return False
        a = json.loads(row["analysis_json"] or "{}")
        verified = verify_profile(
            reply,
            item_id=row["id"],
            path=row["path"],
            content=content,
            body=body_of(a, content) or content,
            templates=templates,
            vocabulary=set(vocabulary),
            model=self.model,
        )
        store.set_ai(
            batch_id,
            row["id"],
            {
                "state": "done",
                "source": "profile",
                "suggestions": [s.model_dump() for s in verified.suggestions],
                "profile": verified.profile,
                "fingerprint": self.fingerprint_of(row),
                "dropped": verified.dropped_fields,
                "note": "Смысловой профиль модели: предложения проверены по цитатам файла, без опоры — отброшены.",
                "calls": calls + 1,
                "failures": failures,
            },
        )
        return True

    # --- the batch review ----------------------------------------------------------------------------------------
    async def _review(self, user: UserContext, batch_id: str, stats: dict[str, Any]) -> None:
        if self.review_calls <= 0:
            return
        service, store = self._service, self._service.store
        sem = await service.semantics(user, batch_id)
        rows = {r["id"]: r for r in store.items(batch_id)}
        fps = self.fingerprints(rows.values())
        current = [i for i in sem.items if not sem.items[i].profile.stale]
        run = store.run(batch_id)
        review = json.loads(run["review_json"]) if run is not None else {}
        done_groups: dict[str, Any] = review.get("groups") or {}
        groups = review_groups(sem, current)
        todo = []
        for members in groups:
            signature = hashlib.sha256(
                "|".join([REVIEW_VERSION, *sorted(f"{i}:{fps[i]}" for i in members)]).encode()
            ).hexdigest()[:16]
            if signature not in done_groups:
                todo.append((signature, members))
        made = 0
        for signature, members in todo:
            if made >= self.review_calls or self._stopping(batch_id, stats):
                break
            prompt, labels = review_request(sem, members, rows)
            run = store.run(batch_id)
            counters = json.loads(run["stats_json"]) if run is not None else {}
            counters["review_calls"] = int(counters.get("review_calls", 0)) + 1
            made += 1
            try:
                reply = parse_review(await self.provider.review_onboarding_batch(prompt))
            except AIProviderError as exc:
                counters["review_failures"] = int(counters.get("review_failures", 0)) + 1
                store.put_run(batch_id, user.user_id, stats_json=json.dumps(counters, ensure_ascii=False))
                logger.info("onboarding ai review failed batch=%s code=%s", batch_id, exc.code)
                if exc.code in STOP_CODES:
                    stats["stop_code"], stats["reason"] = exc.code, stop_reason(exc.code)
                    return
                continue
            if service.is_closed(batch_id):
                return
            result = map_review(reply, labels, rows)
            done_groups[signature] = {"members": {i: fps[i] for i in members}, **result}
            store.put_run(
                batch_id,
                user.user_id,
                stats_json=json.dumps(counters, ensure_ascii=False),
                review_json=json.dumps({"groups": done_groups}, ensure_ascii=False),
                updated_at=_now(),
            )
        left = len(todo) - made
        if left > 0 and not stats.get("stop_code"):
            note = (
                f"Сверка пакета: проверено групп {made} из {len(todo)} (предел {self.review_calls} вызовов за запуск); "
                "остальные — при следующем запуске."
            )
            stats["note"] = " ".join(x for x in (stats.get("note"), note) if x)


# --- review groups: bounded, never every pair ------------------------------------------------------------------
def review_groups(sem: BatchSemantics, items: Iterable[str]) -> list[list[str]]:
    """Which files meet in one batch-review call (≤ GROUP_DOCS each). Every PAIR of files that share an entity
    candidate, a merge suggestion or a link inside the batch should meet at least once; a pair weighs more the more
    specific what it shares (an entity two files name weighs 1, one that seven name 1/6; a merge or a link 1). Groups
    are built greedily around the heaviest pair not met yet, each time adding the file that meets the most unmet
    weight, so the most telling pairs come first, before the call budget ends. An entity more than HUB_DOCS files name
    links no pair by itself. Deterministic (cached groups keep their signatures); a file sharing nothing needs none."""
    wanted = set(items)
    weight: dict[tuple[str, str], float] = {}

    def link(members: Iterable[str], w: float | None = None) -> None:
        found = sorted({m for m in members if m in wanted})
        if not 2 <= len(found) <= HUB_DOCS:
            return
        for pair in combinations(found, 2):
            weight[pair] = weight.get(pair, 0.0) + (w if w is not None else 1.0 / (len(found) - 1))

    for g in sem.groups.values():
        link(m.item_id for m in g.mentions)
    for merge in sem.merges:
        link(
            (
                m.item_id
                for gid in merge.entity_ids
                for g in [sem.groups.get(sem.alias_of.get(gid, ""))]
                if g
                for m in g.mentions
            ),
            1.0,
        )
    for item_id, item in sem.items.items():
        for rel in item.profile.doc_relations:
            if rel.target_item_id:
                link([item_id, rel.target_item_id], 1.0)
    unmet: dict[str, dict[str, float]] = {}
    for (a, b), w in weight.items():
        unmet.setdefault(a, {})[b] = w
        unmet.setdefault(b, {})[a] = w
    groups: list[list[str]] = []
    for a, b in sorted(weight, key=lambda pair: (-weight[pair], pair)):
        if len(groups) >= MAX_REVIEW_GROUPS:
            break
        if b not in unmet[a]:
            continue  # met in an earlier group
        group = [a, b]
        while len(group) < GROUP_DOCS:
            gains: dict[str, float] = {}
            for member in group:
                for other, w in unmet[member].items():
                    if other not in group:
                        gains[other] = gains.get(other, 0.0) + w
            if not gains:
                break
            group.append(min(gains, key=lambda f: (-gains[f], f)))
        for x, y in combinations(group, 2):
            unmet[x].pop(y, None)
            unmet[y].pop(x, None)
        groups.append(group)
    return groups


def review_request(
    sem: BatchSemantics, members: list[str], rows: dict[str, Any]
) -> tuple[OnboardingBatchReviewRequest, dict[str, dict[str, str]]]:
    """Compact profiles (never whole texts) with the server's labels: D (files), P (merge suggestions), R (relations)."""
    labels: dict[str, dict[str, str]] = {"D": {}, "P": {}, "R": {}}
    docs, rels, tags = [], [], []
    for n, item_id in enumerate(members, start=1):
        d_label = f"D{n}"
        labels["D"][d_label] = item_id
        item = sem.items[item_id]
        lines = [
            f"{d_label}: файл {rows[item_id]['path']}; тип {item.effective_type or 'не определён'}; время "
            f"{item.profile.temporal}"
        ]
        lines += [
            f"  сущность: {e.name} [{e.kind}]" + (f" (также: {', '.join(e.aliases)})" if e.aliases else "")
            for e in item.profile.entities
        ]
        for rel in item.relations:
            r_label = f"R{len(labels['R']) + 1}"
            labels["R"][r_label] = rel["relation_id"]
            line = (
                f"{r_label}: {d_label} {rel['subject']['label']} {rel['predicate']} {rel['object']['label']} "
                f"[{rel['polarity']}, {rel['state']}] «{rel['excerpt']}»"
            )
            rels.append(line)
            lines.append("  связь " + line)
        lines += [
            f"  ссылка: {r.predicate} → {r.target_label} «{r.excerpt}»" for r in item.profile.doc_relations
        ]
        lines += [f"  ограничение: {c.get('text')} «{c.get('quote')}»" for c in item.profile.constraints]
        tags += item.tags
        docs.append("\n".join(lines))
    in_chunk = set(members)
    pairs = []
    for merge in sem.merges:
        if merge.decision != "pending":
            continue
        owners = [
            sorted({m.item_id for m in sem.groups[sem.alias_of[g]].mentions} & in_chunk)
            for g in merge.entity_ids
            if sem.alias_of.get(g) in sem.groups
        ]
        if len(owners) != 2 or not all(owners):
            continue
        p_label = f"P{len(labels['P']) + 1}"
        labels["P"][p_label] = merge.merge_id
        where = [", ".join(_d(labels, i) for i in o) for o in owners]
        basis = "псевдоним, названный в документе" if merge.basis == "alias" else "похожее название"
        pairs.append(
            f"{p_label}: {merge.names[0]} ({where[0]}) ~ {merge.names[1]} ({where[1]}); основание: {basis}"
        )
    request = OnboardingBatchReviewRequest(
        documents="\n\n".join(docs),
        pairs="\n".join(pairs),
        relations="\n".join(rels),
        tags=", ".join(dict.fromkeys(tags)),
    )
    return request, labels


def _d(labels: dict[str, dict[str, str]], item_id: str) -> str:
    return next((k for k, v in labels["D"].items() if v == item_id), "?")


def map_review(reply: Any, labels: dict[str, dict[str, str]], rows: dict[str, Any]) -> dict[str, Any]:
    """The reply mapped back to the server's ids; quotes kept only when found in the named file (else dropped)."""
    out: dict[str, Any] = {
        "pairs": {},
        "relations": {},
        "contradictions": [],
        "doc_links": [],
        "tag_merges": [],
    }
    for s in reply.same_entities:
        merge_id = labels["P"].get(str(s.get("pair") or ""))
        if merge_id and s.get("verdict") in ("same", "different", "unclear"):
            out["pairs"][merge_id] = {"verdict": s["verdict"], "reason": s.get("reason") or ""}
    for r in reply.relations:
        rid = labels["R"].get(str(r.get("id") or ""))
        if rid and r.get("verdict") in ("confirm", "reject", "unclear"):
            out["relations"][rid] = {"verdict": r["verdict"], "reason": r.get("reason") or ""}
    for c in reply.contradictions:
        items = [labels["D"][x] for x in c.get("docs") or [] if x in labels["D"]]
        quotes = []
        for q in c.get("quotes") or []:
            owner = next((i for i in items if quote_in_text(q, rows[i]["content"] or "")), None)
            if owner is not None:
                quotes.append({"item_id": owner, "quote": q})
        if len(set(items)) >= 2 and quotes:
            out["contradictions"].append(
                {"item_ids": items, "reason": c.get("reason") or "", "quotes": quotes}
            )
    for link in reply.doc_links:
        src, dst = labels["D"].get(str(link.get("from") or "")), labels["D"].get(str(link.get("to") or ""))
        quote = str(link.get("quote") or "")
        if (
            src
            and dst
            and src != dst
            and link.get("type") in DOC_LINK_TYPES
            and quote_in_text(quote, rows[src]["content"] or "")
        ):
            out["doc_links"].append(
                {
                    "from": src,
                    "to": dst,
                    "type": link["type"],
                    "reason": link.get("reason") or "",
                    "quote": quote,
                }
            )
    for m in reply.tag_merges:
        tags = [t for t in m.get("tags") or [] if t]
        if len(tags) >= 2 and m.get("to") in tags:
            out["tag_merges"].append({"tags": tags, "to": m["to"]})
    return out


def merged_review(review: dict[str, Any], fingerprints: dict[str, str]) -> dict[str, Any]:
    """The verdicts of every reviewed group whose files still have the profiles it saw (a changed file drops them)."""
    out: dict[str, Any] = {
        "pairs": {},
        "relations": {},
        "contradictions": [],
        "doc_links": [],
        "tag_merges": [],
    }
    for group in (review.get("groups") or {}).values():
        members = group.get("members") or {}
        if any(fingerprints.get(i) != fp for i, fp in members.items()):
            continue
        out["pairs"].update(group.get("pairs") or {})
        out["relations"].update(group.get("relations") or {})
        for key in ("contradictions", "doc_links", "tag_merges"):
            out[key] += group.get(key) or []
    return out


__all__ = ["PREDICATE_LABELS", "SemanticRunner", "merged_review", "review_groups"]
