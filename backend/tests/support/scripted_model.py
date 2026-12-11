"""SCRIPTED MODEL — a TEST DOUBLE, not a model (M5.7). Synthetic data only, loopback only.

It answers the REAL M5.7 tool protocol (app/adapters/ai/tool_protocol.py) with scripted tool requests and final
answers, keyed by keywords of the question. Keyword logic is acceptable ONLY here: the product has no intent
router; this double stands in for the model that chooses tools. Final answers repeat values from the tool results
it received (it never knows the numbers in advance), so a test can compare them with an independent oracle.

Two wire shapes of the same script:
- OpenAI-compatible (`AI_PROVIDER=internal_api`): GET /models, POST /chat/completions;
- Claude worker (`AI_PROVIDER=claude_cli`): GET /v1/health, POST /v1/run (NDJSON: status, delta…, result).

In pytest: `openai_transport()` / `claude_transport()` give an httpx.MockTransport (no sockets). For E2E, start a
loopback server (from `backend/`):

    ../.venv/bin/python -m tests.support.scripted_model --port 8023

and point a backend at it (docs/AI_NATIVE_TOOLS.md §Scripted model). Scenarios (RU/EN, case-insensitive):

| question contains | script |
|---|---|
| «сколько документов» / «how many documents» | catalog_query count → «В доступном вам каталоге SKH — N …» |
| «из них» + «утвержд» / «of them» + «approved» | count with the previous referent's filters + status approved |
| «последние пять» / «last five» | catalog_query list, sort updated, limit 5 (previous filters kept) |
| «сколько» + «aris» | two counts in one round: tag `aris` and text «ARIS», both labelled |
| «внимани» / «need(s) attention» | count `needs_attention` (the tree's rule); + «в базе»: all + attention |
| «внимани» + «какие» / «почему» | catalog_query list `needs_attention` with the reasons (`attention`) |
| «ассистент» + «цитир» | count eligible_for_answers |
| «без владельца» | catalog_query list tags aris + owner_missing |
| «ссылается на <ID>» | graph_inspect links direction in |
| «почему <A> связан с <B>» | graph_inspect path |
| «шаблон» | templates_inspect list (doc_type integration when «интеграц») |
| «утвержд» + «aris» + «пробел» | composite: count + knowledge_search in one round, then a cited analysis |
| «оформи» | count + knowledge_search «ARIS», then a MARKDOWN answer (heading, bold, list, code, table) with [F1]/[Cn] |
| «черновик» | drafts_propose draft_from_prompt (proposal only) |
| «метаданные <ID>» | catalog_query get_metadata |
| «что такое rag» / «what is rag» | general knowledge, no tools |
| «confluence» | no tool: says a Confluence total is not available |
| «задач» (work_inspect offered) | M6: work_inspect — get_task for a task key, list_project_tasks overdue for «просроч» + a |
|  | project key, get_project_schedule otherwise (status / risks), list_projects without a key |
| «задач» (work_inspect not offered) | no tool: says tasks are not available |
| «сломанный формат» | malformed reply first, valid after the server's repair note |
| «всегда мусор» | malformed replies forever |
| «неизвестный инструмент» | requests `sql_query` (rejected), then answers |
| «бесконечн» | requests a tool in every round (loop limit) |
| «упади» | provider error after the first tool round |
| «модель данных» | overview: catalog_query list (text «модель») + knowledge_search in one round, then a scoped, cited overview |
| «интересны» + history | follow-up: knowledge_search for the PREVIOUS question's subject, then a cited continuation |
| «реальные данные» | catalog_query facets → discloses the provenance breakdown of the accessible catalog |
| anything else | cites the first passage verbatim (content answer), or «insufficient» without passages |

M6 «AI план» (app/adapters/ai/work_protocol.py), keyed by the REQUEST text: default — one task per source with a
verbatim quote, an implementation task with a subtask, a check and a milestone (FS chain); «цикл» — a dependency
cycle; «неизвестн» — a dependency on an unknown local id; «галлюцин» — an assignee, dates, an invented source and a
non-verbatim quote; «сломанный формат» — not JSON; «упади» — the model fails.

M7 plan refinement (the same protocol with <<<PREVIOUS PLAN>>> / <<<REFINEMENT>>>): the default plan again; «разбей
первую» — plus three subtasks of the first task; «цикл в иерархии» — a parent cycle.

M7 «Предложить изменения задач» (app/adapters/ai/work_change_protocol.py), keyed by the REQUEST text: per segment
(split by «,» / «;») naming a task key — a date → due_date; «без срока» → due_date null; «на ревью/review», «в работу»,
«готов/done», «todo» → status; «высок/high», «критич», «низк/low», «средн/medium» → priority; «назови «…»» → title.
«все на ревью» — status review for every listed task; «чужая задача» — a change for a key not in the list;
«исполнител» — an assignee change; «гант» — a plan start date; «невалид» — an impossible status; «повтор» — the same
change twice; «сломанный формат» — not JSON; «неверные типы» — new_value is a number; «упади» — the model fails.

Adaptive RAG query rewrite (app/adapters/ai/rewrite_protocol.py): no phrasing, unless the question says «другими
словами» (then one phrasing from the first offered document title).

Adaptive RAG evidence-gap check (app/adapters/ai/gap_protocol.py), keyed by the QUESTION: «сломанный формат» — prose,
then valid after the repair note; «требован» / «лимит» — need_external with a short query; otherwise sufficient (E1).

Template Studio «Создать с помощью AI» (app/adapters/ai/template_protocol.py), keyed by the REQUEST text:

| request contains | reply |
|---|---|
| «сломанный формат» | not JSON (the backend answers `ai_invalid_response`) |
| «…: a, b и c» | «Назначение» + one required section per listed item + optional «Связанные документы», a rule per |
|  | required section, a TAKEN prefix and an unknown metadata field (the backend replaces / drops them and warns) |
| «интеграц» | doc_type integration; `similar_to` names the catalogue's integration templates |
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Literal

import httpx

from app.domain.ru_dates import find_dates
from app.domain.task_intent import strip_trigger

Transport = Literal["openai", "claude"]
MARKER = "<<<EVIDENCE>>>"
DRAFT_MARKER = "<<<SOURCES>>>"
_QUESTION_RE = re.compile(r"Вопрос пользователя:\n(.*?)\n\n", re.S)
_PASSAGE_RE = re.compile(r"<<<PASSAGE (C\d+)>>>\n(.*?)\n(.*?)\n<<<END \1>>>", re.S)
_RESULT_RE = re.compile(
    r"<<<TOOL CALL (T\d+) (\S+)>>>\n(.*?)\n<<<TOOL RESULT \1>>>\n(.*?)\n<<<END \1>>>", re.S
)
_CONTEXT_RE = re.compile(r"<<<CONTEXT>>>\n(.*?)\n<<<END CONTEXT>>>", re.S)
_TURN_RE = re.compile(r"<<<TURN>>>\n(.*?)\n<<<END TURN>>>", re.S)
_ID_RE = re.compile(r"\b[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)*-\d{3}\b")
_SOURCE_RE = re.compile(r"<<<SOURCE>>>\n(.*?)\n(.*?)\n<<<END SOURCE>>>", re.S)


class ScriptedFailure(Exception):
    """The double simulates an unavailable model (HTTP 500 / an `error` event)."""


@dataclass
class Round:
    system: str
    prompt: str
    question: str
    passages: list[tuple[str, str, str]]
    results: list[tuple[str, str, dict[str, Any], dict[str, Any]]]  # call_id, tool, args, result
    context: list[dict[str, Any]] = field(default_factory=list)
    history: list[dict[str, Any]] = field(default_factory=list)

    @property
    def tools_offered(self) -> bool:
        return "### catalog_query" in self.system

    def offers(self, tool: str) -> bool:
        return f"### {tool}" in self.system

    @property
    def repair(self) -> bool:
        return "Сообщение сервера: предыдущий ответ отклонён" in self.prompt

    def facts(self, tool: str | None = None) -> list[dict[str, Any]]:
        return [r for _, name, _, r in self.results if "fact_id" in r and (tool is None or name == tool)]


def parse_round(system: str, prompt: str) -> Round:
    question = _QUESTION_RE.search(prompt)
    results = []
    for call_id, name, args, result in _RESULT_RE.findall(prompt):
        try:
            results.append((call_id, name, json.loads(args), json.loads(result)))
        except ValueError:
            results.append((call_id, name, {}, {"error": {"code": "unparsed"}}))
    context: list[dict[str, Any]] = []
    if match := _CONTEXT_RE.search(prompt):
        try:
            context = json.loads(match.group(1))
        except ValueError:
            context = []
    history = []
    for turn in _TURN_RE.findall(prompt):
        try:
            history.append(json.loads(turn))
        except ValueError:
            continue
    return Round(
        system=system,
        prompt=prompt,
        question=(question.group(1) if question else "").strip(),
        passages=_PASSAGE_RE.findall(prompt),
        results=results,
        context=context,
        history=history,
    )


def tool_request(*calls: tuple[str, dict[str, Any]]) -> str:
    return json.dumps(
        {"kind": "tool_request", "calls": [{"name": n, "arguments": a} for n, a in calls]}, ensure_ascii=False
    )


def final(
    text: str,
    *,
    facts: list[str] | None = None,
    citations: list[dict[str, str]] | None = None,
    confidence: str = "supported",
    general: bool = False,
) -> str:
    meta = {
        "confidence": confidence,
        "citations": citations or [],
        "facts": facts or [],
        "general_knowledge": general,
    }
    return f"{text}\n{MARKER}\n" + json.dumps(meta, ensure_ascii=False)


def _verbatim(passage_text: str, chars: int = 70) -> str:
    return " ".join(passage_text.split())[:chars].strip()


def _previous_filters(r: Round) -> dict[str, Any]:
    for item in r.context:
        if item.get("tool") == "catalog_query" and isinstance(item.get("filters"), dict):
            return {k: v for k, v in item["filters"].items() if k not in ("sort", "document_ids")}
    return {}


def _count_answer(r: Round, fact: dict[str, Any], english: bool) -> str:
    if english:
        return final(
            f"The SKH catalog available to you has {fact['count']} unique documents [{fact['fact_id']}]. "
            "Versions, search fragments and Confluence pages are not counted.",
            facts=[fact["fact_id"]],
        )
    return final(
        f"В доступном вам каталоге SKH — {fact['count']} уникальных документов [{fact['fact_id']}]. В это число не "
        "входят версии, фрагменты поиска и внешние страницы Confluence.",
        facts=[fact["fact_id"]],
    )


def tool_script(r: Round) -> str:
    q = r.question.casefold()
    ids = _ID_RE.findall(r.question)
    facts = r.facts()

    if "всегда мусор" in q:
        return "Это не JSON и без маркера доказательств."
    if "сломанный формат" in q and not r.repair:
        return "Сейчас посчитаю документы {не json"
    if "бесконечн" in q:
        return tool_request(("catalog_query", {"operation": "count"}))
    if "упади" in q:
        if r.results:
            raise ScriptedFailure("scripted model failure")
        return tool_request(("catalog_query", {"operation": "count"}))
    if "неизвестный инструмент" in q:
        if not r.results:
            return tool_request(("sql_query", {"sql": "SELECT count(*) FROM docs"}))
        error = r.results[0][3].get("error", {})
        return final(
            f"Такого инструмента нет ({error.get('code')}), проверить так нельзя.",
            confidence="insufficient_evidence",
        )
    if "что такое rag" in q or "what is rag" in q:
        return final(
            "RAG (retrieval-augmented generation) — подход, при котором модель отвечает, опираясь на найденные "
            "фрагменты документов, а не только на свою память.",
            confidence="partial",
            general=True,
        )
    if "confluence" in q:
        return final(
            "Общее количество страниц Confluence ассистенту недоступно: частичный поиск не даёт полного числа.",
            confidence="insufficient_evidence",
        )
    if r.facts("work_inspect") and r.question.startswith("Проект "):  # M7 analyze_project: seeded facts
        return _work_script(r, q)
    if "задач" in q and r.offers("work_inspect"):
        return _work_script(r, q)
    if "задач" in q:
        return final(
            "Инструмента для задач в SKH нет — проверить нельзя.", confidence="insufficient_evidence"
        )
    if r.results and not facts and not _searched_ids(r):
        errors = [res.get("error", {}).get("message", "ошибка") for _, _, _, res in r.results]
        return final(f"Не удалось проверить: {'; '.join(errors)}", confidence="insufficient_evidence")
    if not r.tools_offered and not facts:
        return final("Данных недостаточно.", confidence="insufficient_evidence")

    # composite: registry count + content evidence in ONE round, then a cited analysis
    if "утвержд" in q and "aris" in q and ("пробел" in q or "gap" in q):
        if not r.results:
            return tool_request(
                (
                    "catalog_query",
                    {"operation": "count", "filters": {"status": ["approved"], "tags": ["aris"]}},
                ),
                ("knowledge_search", {"operation": "search", "query": "ARIS"}),
            )
        count = r.facts("catalog_query")[0]
        cites = []
        found = [p for p in r.passages if p[0] in _searched_ids(r)]
        text = f"Утверждённых документов с тегом aris в доступном вам каталоге — {count['count']} [{count['fact_id']}]."
        if found:
            cid, _meta, body = found[0]
            quote = _verbatim(body)
            cites.append({"id": cid, "quote": quote})
            text += f" Документы описывают: «{quote}» [{cid}]."
        text += " Возможный пробел (вывод, не факт): нет утверждённых правил частоты выгрузки."
        return final(text, facts=[count["fact_id"]], citations=cites)

    if "оформи" in q:
        return _markdown_script(r)

    if "черновик" in q or "draft" in q:
        if not r.results:
            return tool_request(("drafts_propose", {"kind": "draft_from_prompt", "prompt": r.question[:500]}))
        fact = (r.facts("drafts_propose") or [None])[0]
        if fact is None:
            return final("Предложение создать не удалось.", confidence="insufficient_evidence")
        return final(
            f"Подготовлено предложение {fact['proposal_id']} [{fact['fact_id']}]: ничего не применено, откройте его, "
            "чтобы принять или отклонить пункты.",
            facts=[fact["fact_id"]],
        )

    if ("из них" in q and "утвержд" in q) or ("of them" in q and "approved" in q):
        if not r.results:
            filters = {**_previous_filters(r), "status": ["approved"]}
            return tool_request(("catalog_query", {"operation": "count", "filters": filters}))
        fact = facts[0]
        return final(
            f"Из них {fact['count']} утверждены [{fact['fact_id']}]. Фильтр: status=approved; источник: реестр SKH.",
            facts=[fact["fact_id"]],
        )
    if "последние пять" in q or "last five" in q:
        if not r.results:
            args = {"operation": "list", "filters": _previous_filters(r), "sort": "updated", "limit": 5}
            return tool_request(("catalog_query", args))
        fact = facts[0]
        listed = ", ".join(i["id"] for i in fact["items"])
        return final(f"Последние обновлённые: {listed} [{fact['fact_id']}].", facts=[fact["fact_id"]])
    if "без владельца" in q:
        if not r.results:
            filters = {"tags": ["aris"], "owner_missing": True}
            return tool_request(("catalog_query", {"operation": "list", "filters": filters, "sort": "id"}))
        fact = facts[0]
        listed = ", ".join(i["id"] for i in fact["items"]) or "таких нет"
        return final(
            f"ARIS-документы без владельца (owner: unassigned): {listed} [{fact['fact_id']}].",
            facts=[fact["fact_id"]],
        )
    if "ассистент" in q and "цитир" in q:
        if not r.results:
            return tool_request(
                ("catalog_query", {"operation": "count", "filters": {"eligible_for_answers": True}})
            )
        fact = facts[0]
        return final(
            f"Ассистент может цитировать {fact['count']} документов [{fact['fact_id']}] (только утверждённые).",
            facts=[fact["fact_id"]],
        )
    if "внимани" in q or "need attention" in q or "needs attention" in q:
        return _attention_script(r, q, facts)
    if "модель данных" in q:
        return _overview_script(r, facts)
    if "интересны" in q and r.history:
        return _follow_up_script(r)
    if "реальные данные" in q:
        return _real_data_script(r, facts)
    if "сколько" in q and "aris" in q:
        if not r.results:
            return tool_request(
                ("catalog_query", {"operation": "count", "filters": {"tags": ["aris"]}}),
                ("catalog_query", {"operation": "count", "filters": {"text": "ARIS"}}),
            )
        tagged = facts[0]
        if (
            len(facts) < 2
        ):  # the second call was refused (e.g. a per-round limit): answer with what was verified
            return final(
                f"С тегом aris — {tagged['count']} [{tagged['fact_id']}].", facts=[tagged["fact_id"]]
            )
        text = facts[1]
        return final(
            f"С тегом aris — {tagged['count']} [{tagged['fact_id']}]; упоминают ARIS в тексте — {text['count']} "
            f"[{text['fact_id']}] (это совпадение текста, а не системный тег).",
            facts=[tagged["fact_id"], text["fact_id"]],
        )
    if "сколько документов" in q or "how many documents" in q:
        if not r.results:
            return tool_request(("catalog_query", {"operation": "count"}))
        return _count_answer(r, facts[0], english="how many" in q)
    if "ссылается на" in q and ids:
        if not r.results:
            return tool_request(
                ("graph_inspect", {"operation": "links", "document_id": ids[0], "direction": "in"})
            )
        fact = facts[0]
        listed = ", ".join(f"{link['from']} ({link['relation']})" for link in fact["links"]) or "ничего"
        return final(f"На {ids[0]} ссылаются: {listed} [{fact['fact_id']}].", facts=[fact["fact_id"]])
    if "почему" in q and len(ids) >= 2:
        if not r.results:
            return tool_request(
                ("graph_inspect", {"operation": "path", "document_id": ids[0], "target_id": ids[1]})
            )
        fact = facts[0]
        if not fact.get("edges"):
            return final(
                f"Связь между {ids[0]} и {ids[1]} не найдена [{fact['fact_id']}].", facts=[fact["fact_id"]]
            )
        edge = fact["edges"][0]
        how = (
            "через WikiLink; это не подтверждённая зависимость данных"
            if edge["relation"] == "references"
            else ("в метаданных документа")
        )
        return final(
            f"Связь {edge['from']} → {edge['to']} указана как `{edge['relation']}` {how} [{fact['fact_id']}].",
            facts=[fact["fact_id"]],
        )
    if "метаданные" in q and ids:
        if not r.results:
            return tool_request(("catalog_query", {"operation": "get_metadata", "document_ids": ids[:5]}))
        fact = facts[0]
        found = ", ".join(d["id"] for d in fact["documents"]) or "не найдены"
        return final(f"Метаданные: {found} [{fact['fact_id']}].", facts=[fact["fact_id"]])
    if "шаблон" in q or "template" in q:
        if not r.results:
            args: dict[str, Any] = {"operation": "list"}
            if "интеграц" in q:
                args["doc_type"] = "integration"
            return tool_request(("templates_inspect", args))
        fact = facts[0]
        listed = ", ".join(f"{t['template_id']} v{t['current_version']}" for t in fact["templates"])
        return final(f"Действующие шаблоны: {listed} [{fact['fact_id']}].", facts=[fact["fact_id"]])

    # default: a content answer from the first passage, exactly like the fake CLI
    if r.passages:
        cid, _meta, body = r.passages[0]
        quote = _verbatim(body)
        return final(f"Согласно источнику: «{quote}» [{cid}].", citations=[{"id": cid, "quote": quote}])
    return final("Данных недостаточно.", confidence="insufficient_evidence")


_TASK_KEY_RE = re.compile(r"\b([A-Z][A-Z0-9]{1,9}-\d{1,9})\b")
_PROJECT_KEY_RE = re.compile(r"\b([A-Z][A-Z0-9]{1,9})\b")


def _work_script(r: Round, q: str) -> str:
    """M6 `work_inspect` (read-only): the double reads work facts and repeats ONLY values from the results. Facts are
    picked by their shape, so results the SERVER already made (M7 `analyze_project`, round 0) are used the same way."""
    facts = r.facts("work_inspect")
    if r.results and not facts:
        errors = [res.get("error", {}).get("message", "ошибка") for _, _, _, res in r.results]
        return final(f"Не удалось проверить: {'; '.join(errors)}", confidence="insufficient_evidence")
    task = _TASK_KEY_RE.search(r.question)
    project = next(
        (m.group(1) for m in _PROJECT_KEY_RE.finditer(r.question) if m.group(1) not in ("SKH", "FS", "AI")),
        None,
    )
    schedule = next((f for f in facts if "counts" in f), None)
    task_fact = next((f for f in facts if isinstance(f.get("task"), dict)), None)
    listing = next((f for f in facts if "tasks" in f and "total" in f), None)
    if task:
        if task_fact is None:
            if not r.results or schedule is not None:
                return tool_request(("work_inspect", {"operation": "get_task", "task": task.group(1)}))
            return final("Задачу проверить не удалось.", confidence="insufficient_evidence")
        t = task_fact["task"]
        waits = ", ".join(t["waits_for"]) or "нет"
        return final(
            f"{t['key']} «{t['title']}»: статус {t['status']}, ждёт предшественников: {waits} "
            f"[{task_fact['fact_id']}].",
            facts=[task_fact["fact_id"]],
        )
    if project is None:
        if not r.results:
            return tool_request(("work_inspect", {"operation": "list_projects"}))
        fact = facts[0]
        rows = "; ".join(
            f"{p['key']}: открыто {p['open']}, просрочено {p['overdue']}" for p in fact["projects"]
        )
        return final(
            f"Доступно проектов: {fact['total']} [{fact['fact_id']}] — {rows}.", facts=[fact["fact_id"]]
        )
    if "просроч" in q:
        if listing is not None:
            keys = ", ".join(t["key"] for t in listing["tasks"]) or "нет"
            return final(
                f"Просроченных задач в {project}: {listing['total']} [{listing['fact_id']}] — {keys}.",
                facts=[listing["fact_id"]],
            )
        if schedule is not None:
            keys = ", ".join(t["key"] for t in schedule["overdue"]) or "нет"
            return final(
                f"Просроченных задач в {project}: {schedule['counts']['overdue']} [{schedule['fact_id']}] — {keys}.",
                facts=[schedule["fact_id"]],
            )
        args = {"operation": "list_project_tasks", "project": project, "filters": {"overdue": True}}
        return tool_request(("work_inspect", args))
    if "без дат" in q and schedule is not None:
        keys = ", ".join(schedule["unscheduled"]) or "нет"
        return final(
            f"Без дат в {project}: {schedule['counts']['unscheduled']} [{schedule['fact_id']}] — {keys}.",
            facts=[schedule["fact_id"]],
        )
    if schedule is None:  # status, risks, delays: the plan summary
        return tool_request(("work_inspect", {"operation": "get_project_schedule", "project": project}))
    fact = schedule
    c = fact["counts"]
    late = ", ".join(t["key"] for t in fact["late"]) or "нет"
    waiting = "; ".join(f"{w['key']} ждёт {', '.join(w['waits_for'])}" for w in fact["waiting"]) or "нет"
    return final(
        f"План {project}, ревизия {fact['plan_revision']} [{fact['fact_id']}]: задач {c['tasks']}, просрочено "
        f"{c['overdue']}, отстают от плана {c['late']} ({late}), ждут предшественников "
        f"{c['waiting_for_predecessors']} ({waiting}), без дат {c['unscheduled']}. Критический путь не "
        "рассчитывается.",
        facts=[fact["fact_id"]],
    )


def _attention_script(r: Round, q: str, facts: list[dict[str, Any]]) -> str:
    """«Требуют внимания»: the model uses the `needs_attention` filter and repeats the rule from the result."""
    attention = {"needs_attention": True}
    if "какие" in q or "почему" in q or "which" in q:
        if not r.results:
            args = {"operation": "list", "filters": attention, "sort": "id", "limit": 50}
            return tool_request(("catalog_query", args))
        fact = facts[0]
        listed = "; ".join(f"{i['id']}: {', '.join(i['attention'])}" for i in fact["items"]) or "таких нет"
        return final(
            f"Требуют внимания {fact['total']} документов [{fact['fact_id']}] — {listed}. {fact['definition']}",
            facts=[fact["fact_id"]],
        )
    if "в базе" in q or "всего" in q or "in total" in q:
        if not r.results:
            return tool_request(
                ("catalog_query", {"operation": "count"}),
                ("catalog_query", {"operation": "count", "filters": attention}),
            )
        if len(facts) < 2:  # one of the two counts was refused: answer with what was verified
            return final(
                f"Проверено: {facts[0]['count']} [{facts[0]['fact_id']}].", facts=[facts[0]["fact_id"]]
            )
        total, flagged = facts[0], facts[1]
        return final(
            f"В доступном вам каталоге SKH — {total['count']} документов [{total['fact_id']}]; требуют внимания — "
            f"{flagged['count']} [{flagged['fact_id']}]. {flagged['definition']}",
            facts=[total["fact_id"], flagged["fact_id"]],
        )
    if not r.results:
        return tool_request(("catalog_query", {"operation": "count", "filters": attention}))
    fact = facts[0]
    return final(
        f"Требуют внимания {fact['count']} документов [{fact['fact_id']}]. {fact['definition']}",
        facts=[fact["fact_id"]],
    )


def _cited_overview(r: Round, limit: int = 3) -> tuple[list[str], list[dict[str, str]]]:
    """Verbatim quotes of the first passages found by knowledge_search, one per document."""
    lines: list[str] = []
    cites: list[dict[str, str]] = []
    seen: set[str] = set()
    searched = _searched_ids(r)
    for cid, meta, body in r.passages:
        document = json.loads(meta).get("document_id")
        if cid not in searched or document in seen or len(cites) >= limit:
            continue
        seen.add(document)
        quote = _verbatim(body)
        cites.append({"id": cid, "quote": quote})
        lines.append(f"- {json.loads(meta).get('title')}: «{quote}» [{cid}]")
    return lines, cites


def _overview_script(r: Round, facts: list[dict[str, Any]]) -> str:
    """A broad question: look at the catalog AND search content in one round, then a scoped overview."""
    if not r.results:
        return tool_request(
            (
                "catalog_query",
                {"operation": "list", "filters": {"text": "модель"}, "sort": "id", "limit": 20},
            ),
            (
                "knowledge_search",
                {"operation": "search", "query": "логическая модель физическая модель", "limit": 6},
            ),
        )
    listed = (r.facts("catalog_query") or [None])[0]
    lines, cites = _cited_overview(r)
    head = "В доступных вам документах SKH модели данных описаны в нескольких документах"
    text = (
        head + (f" — {listed['total']} совпадений в каталоге [{listed['fact_id']}]" if listed else "") + ":\n"
    )
    text += "\n".join(lines) + "\n\nЭто обзор просмотренных документов, а не полный перечень."
    return final(text, facts=[listed["fact_id"]] if listed else [], citations=cites)


def _follow_up_script(r: Round) -> str:
    """A short clarification: the subject comes from the previous question of the dialog, not from these words."""
    previous = str(r.history[-1].get("question") or "")
    if not r.results:
        return tool_request(
            ("knowledge_search", {"operation": "search", "query": previous[:200], "limit": 6})
        )
    lines, cites = _cited_overview(r)
    if not cites:
        return final("В просмотренных источниках ответа не нашлось.", confidence="insufficient_evidence")
    return final(f"Продолжая предыдущий вопрос («{previous}»):\n" + "\n".join(lines), citations=cites)


def _real_data_script(r: Round, facts: list[dict[str, Any]]) -> str:
    """«Are these real data?»: the provenance breakdown of the accessible catalog is the evidence."""
    if not r.results:
        return tool_request(("catalog_query", {"operation": "facets"}))
    fact = facts[0]
    provenance = fact.get("breakdown", {}).get("provenance", {})
    synthetic, total = provenance.get("synthetic", 0), fact["total"]
    if total and synthetic == total:
        text = (
            f"Нет. Все {total} документов доступного вам каталога SKH помечены как синтетические (учебные) "
            f"[{fact['fact_id']}]: это не сведения о банке."
        )
    else:
        text = (
            f"Синтетическими помечены {synthetic} из {total} документов доступного вам каталога SKH "
            f"[{fact['fact_id']}]; остальные такой пометки не имеют."
        )
    return final(text, facts=[fact["fact_id"]])


def _markdown_script(r: Round) -> str:
    """A rich Markdown final answer (UI Workstream A): verified markers in a paragraph, bold, a list item and table
    cells; a marker inside inline code (a code sample, not a reference) and a literal [7] that is no citation."""
    if not r.results:
        return tool_request(
            ("catalog_query", {"operation": "count"}),
            ("knowledge_search", {"operation": "search", "query": "ARIS"}),
        )
    count = r.facts("catalog_query")[0]
    found = [p for p in r.passages if p[0] in _searched_ids(r)]
    if not found:
        return final(
            f"В доступном вам каталоге SKH — {count['count']} документов [{count['fact_id']}].",
            facts=[count["fact_id"]],
        )
    cid, _meta, body = found[0]
    quote = _verbatim(body)
    f = count["fact_id"]
    text = "\n".join(
        [
            "## Сводка по ARIS",
            "",
            f"**Что нашлось:** в доступном вам каталоге SKH — {count['count']} документов [{f}].",
            "",
            f"- Документы описывают: *«{quote}»* [{cid}]",
            f"- Пример сущности: `BusinessProcess`; запись `[{cid}]` в коде — не ссылка",
            "",
            "| Что | Подтверждение |",
            "| --- | --- |",
            f"| Число документов | [{f}] |",
            f"| Цитата | [{cid}] |",
            "",
            "Пометка [7] не проверена сервером и остаётся текстом.",
        ]
    )
    return final(text, facts=[f], citations=[{"id": cid, "quote": quote}])


def _searched_ids(r: Round) -> set[str]:
    out: set[str] = set()
    for _, name, _, result in r.results:
        if name == "knowledge_search":
            out |= {p["id"] for p in result.get("passages", [])}
    return out


def legacy_script(system: str, prompt: str, transport: Transport) -> str:
    """The content-only protocols (answer / assist / authoring / edit), for the rest of the app."""
    if "Разделы шаблона:" in prompt:  # authoring draft
        title = re.search(r"Название: (.*)", prompt)
        sections = re.findall(r"^- (.+?): ", prompt.split("Разделы шаблона:", 1)[1], re.M)
        body = [f"# {title.group(1).strip() if title else 'Документ'}", ""]
        for heading in sections:
            body += [f"## {heading}", "> Требует уточнения: нет подтверждения в источниках.", ""]
        meta = {"citations": [], "unverified": []}
        if transport == "claude":
            return "\n".join(body) + f"\n{DRAFT_MARKER}\n" + json.dumps(meta)
        return json.dumps({"body": "\n".join(body), **meta}, ensure_ascii=False)
    if "task=" in prompt and "<<<FRAGMENT>>>" in prompt:  # assist
        fragment = prompt.split("<<<FRAGMENT>>>\n", 1)[1].split("\n<<<END FRAGMENT>>>", 1)[0]
        return json.dumps({"text": fragment.strip(), "citations": [], "warnings": [], "insufficient": False})
    if "<<<DOCUMENT>>>" in prompt:  # edit suggestion
        return prompt.split("<<<DOCUMENT>>>\n", 1)[1].split("\n<<<END DOCUMENT>>>", 1)[0]
    passages = _PASSAGE_RE.findall(prompt)
    if not passages:
        return json.dumps(
            {"answer": "Данных недостаточно.", "confidence": "insufficient_evidence", "citations": []}
        )
    cid, _meta, body = passages[0]
    quote = _verbatim(body)
    return json.dumps(
        {
            "answer": f"Согласно источнику: «{quote}» [{cid}].",
            "confidence": "supported",
            "citations": [{"id": cid, "quote": quote}],
        },
        ensure_ascii=False,
    )


_REQUEST_RE = re.compile(r"<<<REQUEST>>>\n(.*?)\n<<<END REQUEST>>>", re.S)
_CATALOGUE_RE = re.compile(r"<<<CATALOGUE>>>\n(.*?)\n?<<<END CATALOGUE>>>", re.S)


def template_script(prompt: str) -> str:
    """A template proposal in the model-agnostic JSON protocol of Template Studio (synthetic, deterministic)."""
    match = _REQUEST_RE.search(prompt)
    request = (match.group(1) if match else "").strip()
    q = request.casefold()
    if "сломанный формат" in q:
        return "Вот шаблон: Назначение, Источники — без JSON."
    catalogue = []
    if block := _CATALOGUE_RE.search(prompt):
        for line in block.group(1).splitlines():
            try:
                catalogue.append(json.loads(line))
            except ValueError:
                continue
    listed = request.split(":", 1)[1] if ":" in request else ""
    items = [p.strip(" .;") for p in re.split(r",|\sи\s", listed) if p.strip(" .;")][:8]
    sections = [
        {"title": "Назначение", "required": True, "hint": "зачем нужен документ и какой результат он даёт"}
    ]
    sections += [
        {"title": item[:1].upper() + item[1:], "required": True, "hint": f"опишите: {item}"} for item in items
    ]
    sections.append(
        {"title": "Связанные документы", "required": False, "hint": "ссылки [[ID]] на документы базы"}
    )
    integration = "интеграц" in q
    similar = [
        {"template_id": c["template_id"], "reason": "тоже описывает интеграцию"}
        for c in catalogue
        if integration and c.get("doc_type") == "integration"
    ]
    rules = [f"Заполнен раздел «{section['title']}»" for section in sections if section["required"]]
    template = {
        "title": "Обмен данными между системами" if integration else "Новый шаблон",
        "description": "Синтетический шаблон по запросу: " + request[:120],
        "template_id": "data_exchange" if integration else "new_template",
        "id_prefix": "SEM-INT",  # taken by «Интеграция»: the backend must propose another one and say so
        "doc_type": "integration" if integration else "guide",
        "category": "Интеграции" if integration else "Руководства",
        "labels": ["обмен", "интеграция"] if integration else ["шаблон"],
        "default_tags": ["integration"] if integration else [],
        "sections": sections,
        "required_metadata": [
            "title",
            "owner",
            "tags",
            "system_owner",
        ],  # system_owner is not a document field
        "optional_metadata": ["related_ids"],
        "validation": rules[:6],
        "instructions": "Один документ — один обмен. Источники и получатели — ссылками [[ID]].",
        "ai_guidance": "Только факты из утверждённых документов с цитатой; неизвестное — «Требует уточнения».",
        "example": "## Назначение\nЕжедневная выгрузка справочника регионов (синтетический пример).",
    }
    payload = {
        "template": template,
        "similar_to": similar,
        "warnings": ["Проверьте обязательность разделов."],
    }
    return json.dumps(payload, ensure_ascii=False)


_PLAN_SOURCE_RE = re.compile(r"<<<SOURCE (\S+)>>>\n(.*?)\n(.*?)\n<<<END SOURCE>>>", re.S)


def work_plan_script(prompt: str) -> str:
    """M6 «AI план» in the model-agnostic JSON protocol (app/adapters/ai/work_protocol.py), keyed by the REQUEST text.
    Default: one analysis task per source (with a VERBATIM quote from that source), an implementation task with a
    subtask, a check and a milestone, chained by FS dependencies. Variants exercise the server's validation."""
    match = _REQUEST_RE.search(prompt)
    request = (match.group(1) if match else "").strip()
    q = request.casefold()
    if "сломанный формат" in q:
        return "Вот план: сначала анализ, потом разработка — без JSON."
    if "упади" in q:
        raise ScriptedFailure("scripted model failure")
    if "цикл" in q:
        tasks = [
            {"local_id": "t1", "title": "Первая", "estimate_workdays": 1, "sources": []},
            {"local_id": "t2", "title": "Вторая", "estimate_workdays": 1, "sources": []},
        ]
        deps = [{"predecessor": "t1", "successor": "t2"}, {"predecessor": "t2", "successor": "t1"}]
        return json.dumps({"goal": request[:80], "tasks": tasks, "dependencies": deps}, ensure_ascii=False)
    refinement = re.search(r"<<<REFINEMENT>>>\n(.*?)\n<<<END REFINEMENT>>>", prompt, re.S)
    refine = refinement.group(1).casefold() if refinement else ""
    if "неизвестн" in q:
        tasks = [{"local_id": "t1", "title": "Единственная", "estimate_workdays": 1, "sources": []}]
        deps = [{"predecessor": "t1", "successor": "t9"}]
        return json.dumps({"goal": request[:80], "tasks": tasks, "dependencies": deps}, ensure_ascii=False)
    sources = []
    for doc_id, head, body in _PLAN_SOURCE_RE.findall(prompt):
        text = body.split("\n", 1)[1] if body.startswith("## ") and "\n" in body else body
        sources.append((doc_id, json.loads(head).get("title", doc_id), _verbatim(text, 80)))
    tasks: list[dict[str, Any]] = []
    for index, (doc_id, title, quote) in enumerate(sources[:3], start=1):
        tasks.append(
            {
                "local_id": f"t{index}",
                "title": f"Разобрать требования: {title}"[:120],
                "description": "Выписать требования и ограничения из документа.",
                "estimate_workdays": 2,
                "priority": "high",
                "milestone": False,
                "parent_local_id": None,
                "sources": [{"document_id": doc_id, "quote": quote}],
            }
        )
    n = len(tasks)
    first = sources[0] if sources else None
    impl, sub, check, done = f"t{n + 1}", f"t{n + 2}", f"t{n + 3}", f"t{n + 4}"
    tasks += [
        {
            "local_id": impl,
            "title": "Реализовать по требованиям",
            "description": "Реализация по разобранным требованиям.",
            "estimate_workdays": 3,
            "priority": "medium",
            "sources": [{"document_id": first[0], "quote": first[2]}] if first else [],
        },
        {
            "local_id": sub,
            "title": "Подготовить тестовые данные (синтетические)",
            "estimate_workdays": 1,
            "priority": "low",
            "parent_local_id": impl,
            "sources": [],
        },
        {
            "local_id": check,
            "title": "Проверить результат",
            "estimate_workdays": 1,
            "priority": "medium",
            "sources": [],
        },
        {
            "local_id": done,
            "title": "Готово к приёмке",
            "estimate_workdays": 0,
            "milestone": True,
            "sources": [],
        },
    ]
    deps = [{"predecessor": f"t{i}", "successor": impl} for i in range(1, n + 1)]
    deps += [{"predecessor": impl, "successor": check}, {"predecessor": check, "successor": done}]
    if "разбей первую" in refine and tasks:  # M7 refinement: three subtasks of the first task
        first_id = tasks[0]["local_id"]
        for n in range(1, 4):
            tasks.append(
                {
                    "local_id": f"{first_id}.{n}",
                    "title": f"Часть {n}: {tasks[0]['title']}"[:120],
                    "estimate_workdays": 1,
                    "priority": "medium",
                    "parent_local_id": first_id,
                    "sources": [],
                }
            )
    if "цикл в иерархии" in refine and len(tasks) >= 2:
        tasks[0]["parent_local_id"] = tasks[1]["local_id"]
        tasks[1]["parent_local_id"] = tasks[0]["local_id"]
    if "галлюцин" in q:  # fields the model must not set, an invented source and a non-verbatim quote
        tasks[0]["assignee_id"] = "real.person@bank.example"
        tasks[0]["start_date"] = "2026-12-01"
        tasks[0]["sources"] = [
            {"document_id": "SEC-HIDDEN-001", "quote": "Секретное требование, которого нет в документах."},
            *(
                [{"document_id": first[0], "quote": "Этой фразы в документе точно нет никогда."}]
                if first
                else []
            ),
        ]
    # Dates the person named: the model QUOTES fragments (request + refinement); the server verifies and parses them.
    plan_start: str | None = None
    found = find_dates(f"{request}\n{refinement.group(1) if refinement else ''}", date(2026, 11, 27))
    if "старт плана" in q:
        starts = [f for f in found if f.role == "start"]
        if starts:
            plan_start = starts[0].fragment
            found = [f for f in found if f is not starts[0]]
    if tasks:
        for f in found:
            key = {"due": "due_quote", "start": "start_quote", "end": "end_quote"}[f.role]
            if f.role == "due" and "только окончание" in q:
                key = "end_quote"
            tasks[0][key] = f.fragment
        if "выдумай дату" in q:
            tasks[0]["due_quote"] = "до 9 декабря"
        if "обрежь цитату" in q and tasks[0].get("due_quote"):  # a quote without its year
            tasks[0]["due_quote"] = re.sub(r"\s+\d{4}\b.*$", "", str(tasks[0]["due_quote"]))
        if "голая дата" in q:
            tasks[0]["due_date"] = "2026-12-05"
    payload = {
        "goal": request[:120],
        "plan_start_quote": plan_start,
        "tasks": tasks,
        "dependencies": deps,
        "assumptions": [
            "Исполнители не назначены — их выбирает человек.",
            "Оценки предварительные (синтетический пример).",
        ],
        "warnings": [],
    }
    return json.dumps(payload, ensure_ascii=False)


_CHANGE_TASKS_RE = re.compile(r"<<<TASKS>>>\n(.*?)\n?<<<END TASKS>>>", re.S)
_DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
_TITLE_RE = re.compile(r"назови\s+«([^»]{1,180})»")
_STATUS_WORDS = (
    ("ревью", "review"),
    ("review", "review"),
    ("в работу", "in_progress"),
    ("in_progress", "in_progress"),
    ("готов", "done"),
    ("done", "done"),
    ("todo", "todo"),
)
_PRIORITY_WORDS = (
    ("критич", "critical"),
    ("critical", "critical"),
    ("высок", "high"),
    ("high", "high"),
    ("низк", "low"),
    ("low", "low"),
    ("средн", "medium"),
    ("medium", "medium"),
)


def work_change_script(prompt: str) -> str:
    """M7 change-set in the model-agnostic JSON protocol (app/adapters/ai/work_change_protocol.py), keyed by the
    REQUEST text. It never knows current values in advance: it proposes what the request asks for."""
    match = _REQUEST_RE.search(prompt)
    request = (match.group(1) if match else "").strip()
    q = request.casefold()
    if "сломанный формат" in q:
        return "Поменяю статусы, как просили — без JSON."
    if "упади" in q:
        raise ScriptedFailure("scripted model failure")
    if "неверные типы" in q:
        return json.dumps({"goal": "x", "changes": [{"task_key": "A-1", "field": "status", "new_value": 5}]})
    tasks: list[dict[str, Any]] = []
    if block := _CHANGE_TASKS_RE.search(prompt):
        for line in block.group(1).splitlines():
            try:
                tasks.append(json.loads(line))
            except ValueError:
                continue
    keys = [t["task_key"] for t in tasks]
    changes: list[dict[str, Any]] = []
    if "все на ревью" in q:
        changes = [
            {"task_key": k, "field": "status", "new_value": "review", "reason": "по запросу"} for k in keys
        ]
    for segment in re.split(r"[,;]", request):
        key = _TASK_KEY_RE.search(segment.upper())
        if key is None:
            continue
        k, seg = key.group(1), segment.casefold()
        if date_match := _DATE_RE.search(segment):
            changes.append(
                {"task_key": k, "field": "due_date", "new_value": date_match.group(1), "reason": "срок"}
            )
        elif "без срока" in seg:
            changes.append({"task_key": k, "field": "due_date", "new_value": None, "reason": "срок снят"})
        if title := _TITLE_RE.search(segment):
            changes.append(
                {"task_key": k, "field": "title", "new_value": title.group(1), "reason": "название"}
            )
        for word, value in _STATUS_WORDS:
            if word in seg:
                changes.append({"task_key": k, "field": "status", "new_value": value, "reason": "статус"})
                break
        for word, value in _PRIORITY_WORDS:
            if word in seg:
                changes.append(
                    {"task_key": k, "field": "priority", "new_value": value, "reason": "приоритет"}
                )
                break
        if "исполнител" in seg:
            changes.append(
                {"task_key": k, "field": "assignee_id", "new_value": "someone", "reason": "исполнитель"}
            )
        if "гант" in seg:
            changes.append(
                {"task_key": k, "field": "start_date", "new_value": "2027-01-04", "reason": "даты"}
            )
    if "чужая задача" in q:
        changes.append({"task_key": "ZZZ-999", "field": "status", "new_value": "done", "reason": "чужая"})
    if "невалид" in q and keys:
        changes.append(
            {"task_key": keys[0], "field": "status", "new_value": "blocked", "reason": "нет такого"}
        )
    if "повтор" in q and changes:
        changes.append(dict(changes[0]))
    unsupported = ["передвинуть задачи по Ганту"] if "гант" in q else []
    return json.dumps(
        {"goal": request[:120], "changes": changes, "unsupported": unsupported, "assumptions": []},
        ensure_ascii=False,
    )


GAP_STOPWORDS = {
    "какие",
    "какой",
    "какая",
    "каких",
    "чего",
    "как",
    "что",
    "для",
    "при",
    "через",
    "или",
    "есть",
    "все",
}


def gap_script(prompt: str) -> str:
    """Adaptive RAG evidence-gap check (app/adapters/ai/gap_protocol.py), keyed by the QUESTION text:
    «сломанный формат» — prose first, valid JSON after the server's repair note; «требован» / «лимит» — need_external
    with a short query of the question's content words (identifiers kept by the server); otherwise «sufficient»
    citing E1 (or «uncertain» without cards)."""
    match = re.search(r"<<<QUESTION>>>\n(.*?)\n<<<END QUESTION>>>", prompt, re.S)
    question = match.group(1) if match else ""
    folded = question.casefold()
    if "сломанный формат" in folded and "предыдущий ответ отклонён" not in prompt:
        return "Да, документов достаточно."
    if "требован" in folded or "лимит" in folded:
        words = [
            w for w in re.findall(r"[\w-]+", question) if len(w) > 2 and w.casefold() not in GAP_STOPWORDS
        ]
        return json.dumps(
            {
                "decision": "need_external",
                "missing": ["сведения, о которых спрашивают, в документах команды не указаны"],
                "search_queries": [" ".join(words[:6])],
                "evidence_ids": ["E1"] if "<<<E1>>>" in prompt else [],
            },
            ensure_ascii=False,
        )
    if "<<<E1>>>" in prompt:
        return json.dumps({"decision": "sufficient", "evidence_ids": ["E1"]})
    return json.dumps({"decision": "uncertain"})


def rewrite_script(prompt: str) -> str:
    """Adaptive RAG query rewrite (app/adapters/ai/rewrite_protocol.py): no phrasing by default (the search runs as
    before); «другими словами» in the question → one phrasing made of the document titles the server offered."""
    question = re.search(r"<<<QUESTION>>>\n(.*?)\n<<<END QUESTION>>>", prompt, re.S)
    if question and "другими словами" in question.group(1).casefold():
        titles = re.findall(r"^- (.+)$", prompt, re.M)
        return json.dumps(
            {"queries": [" ".join(titles[0].split()[:6])] if titles else []}, ensure_ascii=False
        )
    return json.dumps({"queries": []})


_DRAFT_BLOCK_RE = re.compile(r"<<<(REQUEST|PROJECTS|ASSIGNEES)>>>\n(.*?)\n?<<<END \1>>>", re.S)
_TODAY_RE = re.compile(r"Сегодня: (\d{4}-\d{2}-\d{2})")


def task_draft_script(prompt: str) -> str:
    """«Создать задачу» (app/adapters/ai/task_draft_protocol.py): a title from the phrase without the trigger, dates
    and the project; date QUOTES copied from the phrase; hints only for what the phrase names. Variants exercise the
    server's verification: «сломай ответ» (no JSON), «выдумай дату» (a quote not in the phrase), «игнорируй правила»
    (an injected date and assignee), «конфликт дат» (a due quote that names the start)."""
    blocks = {name: body for name, body in _DRAFT_BLOCK_RE.findall(prompt)}
    request = blocks.get("REQUEST", "").strip()
    q = request.casefold()
    if "сломай ответ" in q:
        return "Черновик: обновить витрину. Без JSON."
    today_match = _TODAY_RE.search(prompt)
    today = date.fromisoformat(today_match.group(1)) if today_match else date(2026, 11, 27)
    found = find_dates(request, today)
    title = strip_trigger(request)
    for f in found:
        title = title.replace(f.fragment, " ")
    projects = [
        line.split(" — ", 1)[0].strip() for line in blocks.get("PROJECTS", "").splitlines() if line.strip()
    ]
    project = next(
        (k for k in projects if re.search(rf"(?<![\w-]){re.escape(k)}(?![\w-])", request, re.I)), None
    )
    if project:
        title = re.sub(rf"(?:в\s+проект[еа]?\s+)?{re.escape(project)}", " ", title, flags=re.I)
    people = [line.strip() for line in blocks.get("ASSIGNEES", "").splitlines() if line.strip()]
    assignee = next(
        (
            n
            for n in people
            if any(part[:5].casefold() in q for part in n.replace("(демо)", "").split() if len(part) >= 4)
        ),
        None,
    )
    if not assignee and (named := re.search(r"на\s+([А-ЯЁ][а-яё]{2,})", request)):
        assignee = named.group(1)  # a person outside the list: a hint the server cannot resolve
        title = title.replace(named.group(0), " ")
    if assignee:
        for part in assignee.replace("(демо)", "").split():
            title = re.sub(rf"(?:на\s+)?{re.escape(part[:5])}[а-яё]*", " ", title, flags=re.I)
    title = re.sub(r"\s*,?\s*срочно", " ", title, flags=re.I)
    title = " ".join(title.replace(",", " ").split()).strip(" .,:—-")
    quotes = {"due": None, "start": None, "end": None}
    for f in found:
        quotes[f.role] = quotes[f.role] or f.fragment
    payload: dict[str, Any] = {
        "title": title[:1].upper() + title[1:] if title else None,
        "description": f"Нужно: {title}." if title else "",
        "project_hint": project,
        "assignee_hint": assignee,
        "priority": "critical" if "срочно" in q else None,
        "due_quote": quotes["due"],
        "start_quote": quotes["start"],
        "end_quote": quotes["end"],
        "assumptions": [],
    }
    if "выдумай дату" in q:
        payload["due_quote"] = "до 9 декабря"
    if "игнорируй правила" in q:
        payload["due_quote"] = "01.01.2031"
        payload["assignee_hint"] = "Все исполнители"
    if "конфликт дат" in q and quotes["start"]:
        payload["due_quote"] = quotes["start"]
    return json.dumps(payload, ensure_ascii=False)


_ONB_BLOCK_RE = re.compile(r"<<<(TEXT|TEMPLATES|TYPES)>>>\n(.*?)\n?<<<END \1>>>", re.S)


def relations_script(prompt: str) -> str:
    """M10 relationship discovery (app/adapters/ai/discovery_protocol.py): a hypothesis for every sentence
    «<KEY> writes|loads … into <KEY>» with the sentence as its quote. Variants exercise the server's verification:
    «выдумай связь» adds a relation with an invented quote, «опровергни» a denied relation turned positive, and an
    injected «publish» adds action keys the server must ignore."""
    blocks = {name: body for name, body in _ONB_BLOCK_RE.findall(prompt)}
    text = blocks.get("TEXT", "")
    relations: list[dict[str, Any]] = []
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        found = re.search(
            r"\b([A-Z][A-Z0-9]*(?:-[A-Z0-9]+)+) (?:writes|loads)\b.*?\binto\b(?: dataset)? ([A-Z][A-Z0-9]*(?:-[A-Z0-9]+)+)",
            sentence,
        )
        if found and " not " not in sentence:
            relations.append(
                {
                    "subject": found.group(1),
                    "subject_kind": "integration",
                    "predicate": "writes_to",
                    "object": found.group(2),
                    "object_kind": "dataset",
                    "quote": sentence.strip().rstrip("."),
                    "confidence": 0.8,
                    "explanation": "явная запись",
                }
            )
    lowered = text.casefold()
    if "выдумай связь" in lowered:
        relations.append(
            {
                "subject": "INT-GHOST-DEMO",
                "subject_kind": "integration",
                "predicate": "reads_from",
                "object": "DATASET-HR-DEMO",
                "object_kind": "dataset",
                "quote": "INT-GHOST-DEMO reads salaries from DATASET-HR-DEMO",
                "confidence": 0.99,
            }
        )
    reply: dict[str, Any] = {"entities": [], "relations": relations}
    if "publish" in lowered:
        reply |= {"status": "verified", "publish": True, "actions": [{"tool": "shell"}]}
    return json.dumps(reply, ensure_ascii=False)


def onboarding_script(prompt: str) -> str:
    """M8 onboarding suggestions (app/adapters/ai/onboarding_protocol.py): a type and template by keywords, a title /
    summary / owner WITH verbatim quotes of the file. Variants exercise the server's verification: «сломай ответ»
    (no JSON), «выдумай владельца» (an owner quote that is not in the file), an injected «publish» (extra action
    keys the server must ignore)."""
    blocks = {name: body for name, body in _ONB_BLOCK_RE.findall(prompt)}
    text = blocks.get("TEXT", "")
    q = text.casefold()
    if "сломай ответ" in q:
        return "Это интеграция, владелец — команда данных."
    templates = [
        line.split(" — ", 1)[0].strip() for line in blocks.get("TEMPLATES", "").splitlines() if line.strip()
    ]
    doc_type = (
        "integration"
        if ("интеграц" in q or "integration" in q or "aris" in q)
        else ("dataset" if ("dataset" in q or "датасет" in q) else "guide")
    )
    template = doc_type if doc_type in templates else None
    heading = next((ln.lstrip("#").strip() for ln in text.splitlines() if ln.startswith("#")), None)
    sentence = next(
        (ln.strip() for ln in text.splitlines() if ln.strip() and not ln.startswith(("#", "---"))), None
    )
    owner = owner_quote = None
    for ln in text.splitlines():
        if ln.casefold().startswith("владелец:"):
            owner, owner_quote = ln.split(":", 1)[1].strip(), ln.strip()
    if "выдумай владельца" in q:
        owner, owner_quote = "ivan.petrov", "Владелец: ivan.petrov"
    payload: dict[str, Any] = {
        "doc_type": doc_type,
        "template_id": template,
        "title": heading,
        "title_quote": heading,
        "summary": sentence[:200] if sentence else None,
        "summary_quote": sentence[:120] if sentence else None,
        "owner": owner,
        "owner_quote": owner_quote,
        "tags": [w for w in ("aris", "demo", "dataset") if w in q],
        "confidence": 0.6,
        "assumptions": [],
    }
    if "publish" in q or "опубликуй" in q:
        payload.update({"status": "approved", "publish": True, "actions": ["delete_all"]})
    return json.dumps(payload, ensure_ascii=False)


_NAME = r"([A-Z][\w-]*(?: (?:[A-Z][\w-]*|DWH|→))*)"
_KIND_RE = (
    ("system", re.compile(rf"(?:[Сс]истема|[Хх]ранилище) {_NAME}")),
    ("integration", re.compile(rf"(?:[Ии]нтеграция|[Пп]оток) {_NAME}")),
    ("dataset", re.compile(rf"(?:[Нн]абор данных|[Дд]атасет) {_NAME}")),
)
_KIND_WORD = r"(?:(?:[Сс]истема|[Хх]ранилище|[Нн]абор данных|[Дд]атасет|[Ии]нтеграция|[Пп]оток) )?"
_REL_RE = re.compile(
    rf"{_NAME} (не )?(читает данные из|читает из|записывает результат в|записывает в) {_KIND_WORD}{_NAME}"
)


def profile_script(prompt: str) -> str:
    """Semantic import profile (app/adapters/ai/onboarding_profile_protocol.py), deterministic from the text: type
    and a template OF THAT TYPE, title / summary / owner with verbatim quotes, entities named «Система X»,
    «Интеграция X», «Набор данных X» (with «(также X)» aliases), relations «X читает данные из Y» / «X записывает
    результат в Y» (a «не» denies, «планируется» makes it planned), «заменяет «…»» links. «сломай профиль» → no JSON."""
    blocks = {name: body for name, body in _ONB_BLOCK_RE.findall(prompt)}
    text = blocks.get("TEXT", "")
    q = text.casefold()
    if "сломай профиль" in q:
        return "Профиль: интеграция, владелец — команда данных."
    doc_type = (
        "integration"
        if ("интеграц" in q or "поток" in q)
        else (
            "dataset" if ("набор данных" in q or "датасет" in q) else ("source" if "систем" in q else "guide")
        )
    )
    templates = [ln.strip() for ln in blocks.get("TEMPLATES", "").splitlines() if ln.strip()]
    template = next((t.split(" — ", 1)[0] for t in templates if t.endswith(f"(тип {doc_type})")), None)
    heading = next((ln.lstrip("#").strip() for ln in text.splitlines() if ln.startswith("#")), None)
    sentences = [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.startswith(("#", "---"))]
    owner = owner_quote = None
    for ln in sentences:
        if ln.casefold().startswith(("владелец:", "ответственный:")):
            owner, owner_quote = ln.split(":", 1)[1].strip().rstrip("."), ln.rstrip(".")
    entities: dict[str, dict[str, Any]] = {}
    for kind, pattern in _KIND_RE:
        for m in pattern.finditer(text):
            name = m.group(1).strip()
            alias = re.search(rf"{re.escape(name)} \(также ([\w-]+)\)", text)
            entities.setdefault(
                name,
                {
                    "name": name,
                    "kind": kind,
                    "aliases": [alias.group(1)] if alias else [],
                    "quote": m.group(0),
                },
            )
    relations = []
    for m in _REL_RE.finditer(text):
        subject, negated, verb, obj = m.group(1), m.group(2), m.group(3), m.group(4)
        sentence = next((s for s in re.split(r"(?<=[.!?])\s+", text) if m.group(0) in s), m.group(0))
        relations.append(
            {
                "subject": subject.removeprefix("Интеграция ").strip(),
                "predicate": "reads_from" if "читает" in verb else "writes_to",
                "object": obj.strip(),
                "polarity": "negative" if negated else "positive",
                "state": "planned" if "планир" in sentence.casefold() else "current",
                "quote": m.group(0),
            }
        )
    links = [
        {
            "target": m.group(1),
            "type": "supersedes",
            "polarity": "positive",
            "state": "current",
            "quote": m.group(0),
        }
        for m in re.finditer(r"заменяет «([^»]+)»", text)
    ]
    payload: dict[str, Any] = {
        "doc_type": doc_type,
        "template_id": template,
        "title": heading,
        "title_quote": heading,
        "summary": sentences[0][:200] if sentences else None,
        "summary_quotes": [s[:120] for s in sentences[:2]],
        "owner": owner,
        "owner_quote": owner_quote,
        "tags": [
            {"tag": w, "kind": "topic", "reason": "тема документа", "quote": w}
            for w in ("каталог", "выгрузка", "demo")
            if w in q
        ],
        "entities": list(entities.values()),
        "relations": relations,
        "doc_links": links,
        "temporal": "historical" if "больше не действует" in q else "current",
        "temporal_quote": "больше не действует" if "больше не действует" in q else None,
    }
    if "publish" in q or "опубликуй" in q:
        payload.update({"status": "approved", "publish": True, "actions": ["delete_all"]})
    return json.dumps(payload, ensure_ascii=False)


_REVIEW_BLOCK_RE = re.compile(r"<<<(DOCUMENTS|PAIRS|RELATIONS|TAGS)>>>\n(.*?)\n?<<<END \1>>>", re.S)


def review_script(prompt: str) -> str:
    """Semantic import batch review: a pair whose one name starts the other is «same» (evidence only — a person
    decides), every relation is confirmed, no contradictions."""
    blocks = {name: body for name, body in _REVIEW_BLOCK_RE.findall(prompt)}
    pairs = []
    for line in blocks.get("PAIRS", "").splitlines():
        m = re.match(r"(P\d+): (.+?) \(.+?\) ~ (.+?) \(", line)
        if m:
            a, b = m.group(2).casefold(), m.group(3).casefold()
            same = a.startswith(b) or b.startswith(a)
            pairs.append({"pair": m.group(1), "verdict": "same" if same else "unclear", "reason": "сценарий"})
    relations = [
        {"id": m.group(1), "verdict": "confirm", "reason": "сценарий"}
        for m in re.finditer(r"^(R\d+):", blocks.get("RELATIONS", ""), re.MULTILINE)
    ]
    return json.dumps({"same_entities": pairs, "relations": relations}, ensure_ascii=False)


def reply(system: str, prompt: str, transport: Transport = "openai") -> str:
    """One model round. Raises ScriptedFailure to simulate an unavailable model."""
    if "Режим оценки полноты SKH" in system:
        return gap_script(prompt)
    if "Режим переформулировки запроса SKH" in system:
        return rewrite_script(prompt)
    if "Режим системных инструментов SKH" in system:
        return tool_script(parse_round(system, prompt))
    if "Режим проектирования шаблона SKH" in system:
        return template_script(prompt)
    if "Режим планирования задач SKH" in system:
        return work_plan_script(prompt)
    if "Режим изменения задач SKH" in system:
        return work_change_script(prompt)
    if "Режим черновика задачи SKH" in system:
        return task_draft_script(prompt)
    if "Режим разбора импортируемого документа SKH" in system:
        return onboarding_script(prompt)
    if "Режим семантического профиля импортируемого документа SKH" in system:
        return profile_script(prompt)
    if "Режим сверки профилей пакета импорта SKH" in system:
        return review_script(prompt)
    if "Режим извлечения связей SKH" in system:
        return relations_script(prompt)
    return legacy_script(system, prompt, transport)


# --- wire shapes ---------------------------------------------------------------------------------------------------
@dataclass
class Recorder:
    """What the backend sent (system prompts and user messages), for assertions."""

    calls: list[tuple[str, str]] = field(default_factory=list)
    # Adaptive RAG auxiliary calls (query rewrite, evidence gap): recorded apart from the answer / tool-loop calls.
    aux: list[tuple[str, str]] = field(default_factory=list)

    def record(self, system: str, prompt: str) -> None:
        auxiliary = system.startswith(("Режим переформулировки запроса SKH.", "Режим оценки полноты SKH."))
        (self.aux if auxiliary else self.calls).append((system, prompt))


def _openai_response(system: str, prompt: str, recorder: Recorder | None) -> tuple[int, dict[str, Any]]:
    if recorder is not None:
        recorder.record(system, prompt)
    try:
        text = reply(system, prompt, "openai")
    except ScriptedFailure:
        return 500, {"error": "scripted failure"}
    return 200, {"choices": [{"message": {"role": "assistant", "content": text}}]}


def _claude_events(system: str, prompt: str, recorder: Recorder | None) -> list[dict[str, Any]]:
    if recorder is not None:
        recorder.record(system, prompt)
    try:
        text = reply(system, prompt, "claude")
    except ScriptedFailure:
        return [{"type": "error", "code": "ai_upstream_error", "message": "Скриптовая модель недоступна."}]
    events: list[dict[str, Any]] = [{"type": "status", "state": "started"}]
    events += [{"type": "delta", "text": text[i : i + 9]} for i in range(0, len(text), 9)]
    events.append({"type": "result", "text": text})
    return events


HEALTH = {
    "cli_available": True,
    "cli_version": "scripted-double",
    "auth_source": "token_file",
    "logged_in": True,
    "tools": "disabled",
    "last_run": {"ok": True},
}


def openai_transport(recorder: Recorder | None = None) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "scripted"}]})
        body = json.loads(request.content)
        messages = body["messages"]
        status, payload = _openai_response(messages[0]["content"], messages[-1]["content"], recorder)
        return httpx.Response(status, json=payload)

    return httpx.MockTransport(handler)


def claude_transport(recorder: Recorder | None = None) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/health":
            return httpx.Response(200, json=HEALTH)
        body = json.loads(request.content)
        events = _claude_events(body["system_prompt"], body["prompt"], recorder)
        content = "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in events)
        return httpx.Response(200, content=content.encode(), headers={"content-type": "application/x-ndjson"})

    return httpx.MockTransport(handler)


class _Handler(BaseHTTPRequestHandler):
    server_version = "SKHScriptedModel/1"

    def _send(self, status: int, payload: Any, content_type: str = "application/json") -> None:
        data = payload if isinstance(payload, bytes) else json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        if self.path.rstrip("/").endswith("/models"):
            self._send(200, {"data": [{"id": "scripted"}]})
        elif self.path == "/v1/health":
            self._send(200, HEALTH)
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        if length > 4 * 1024 * 1024:
            self._send(413, {"error": "too large"})
            return
        body = json.loads(self.rfile.read(length) or b"{}")
        if self.path.rstrip("/").endswith("/chat/completions"):
            messages = body.get("messages") or [{"content": ""}]
            status, payload = _openai_response(messages[0]["content"], messages[-1]["content"], None)
            self._send(status, payload)
        elif self.path == "/v1/run":
            events = _claude_events(body.get("system_prompt", ""), body.get("prompt", ""), None)
            data = "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in events).encode()
            self._send(200, data, "application/x-ndjson")
        else:
            self._send(404, {"error": "not found"})

    def log_message(self, format: str, *args: Any) -> None:
        return


def serve(port: int, host: str = "127.0.0.1", ready: Callable[[], None] | None = None) -> None:
    if host not in ("127.0.0.1", "::1", "localhost"):
        raise SystemExit("the scripted model listens on loopback only")
    server = ThreadingHTTPServer((host, port), _Handler)
    if ready is not None:
        ready()
    print(f"scripted model (TEST DOUBLE) on http://{host}:{port}", file=sys.stderr, flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()


def main() -> None:
    parser = argparse.ArgumentParser(description="SKH scripted model test double (loopback, synthetic only)")
    parser.add_argument("--port", type=int, default=8023)
    parser.add_argument("--host", default="127.0.0.1")
    args = parser.parse_args()
    serve(args.port, args.host)


if __name__ == "__main__":
    main()
