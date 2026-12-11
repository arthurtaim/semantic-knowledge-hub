"""The answer of a workflow: the validated narrative of the existing answer pipeline (optional) + the server's typed
sections (verified facts, conflicts, gaps, unknowns, excluded sources, scope). Every citation is a verified quote."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

from app.adapters.knowledge.base import KnowledgeSnapshot
from app.domain.actuality import SourceActuality
from app.domain.models import (
    AskResponse,
    Citation,
    Confidence,
    DocumentRecord,
    ExcludedSource,
    SkillRef,
    SystemFact,
)
from app.domain.status_labels import DEPRECATED_SOURCES_WARNING, DRAFT_SOURCES_WARNING
from app.domain.workflow import QUOTE_KINDS, EvidenceItem, LinkInfo, PathInfo, WorkflowResult
from app.orchestration.claims import PREDICATE_LABEL, value_label
from app.services.assistant import actuality_warnings, excerpt_display

# M14.1 ER-02
NARRATIVE_ISSUES_WARNING = (
    "Текст ответа модели расходится с проверенными цитатами — см. «Проверка текста ответа по цитатам»; опирайтесь на "
    "проверенные факты."
)
NARRATIVE_UNCHECKED_WARNING = (
    "Текст модели не проверен по смыслу: сверка с цитатами недоступна — опирайтесь на проверенные факты ниже."
)
# M14 final: no sign of risk — the review call did not run (adaptive mode), the text is unchecked all the same
NARRATIVE_SKIPPED_WARNING = (
    "Текст модели не проверялся по смыслу: признаков риска (противоречие, условие, время, среда, новое число) нет — "
    "опирайтесь на проверенные факты ниже."
)

STATE_NOTES = {
    "completed_partial": "Процесс выполнен частично: часть шагов не завершена (подробности в шагах).",
    "budget_exhausted": "Бюджет процесса исчерпан: показано то, что успели проверить.",
    "cancelled": "Процесс остановлен.",
    "stale_snapshot": "Документ изменился во время проверки: цитаты старой ревизии не показаны как факты.",
    "tool_error": "Инструмент недоступен: проверка выполнена не полностью.",
    "model_unavailable": "Модель недоступна: ответ составлен сервером по проверенным фрагментам.",
    "sources_changed": "Часть прочитанных источников стала недоступна во время ответа: ответ не показан. "
    "Задайте вопрос ещё раз.",
}
CONFLICT_LABEL = {
    "real": "Реальное противоречие",
    "possible": "Возможное противоречие",
    "insufficient_evidence": "Недостаточно данных для сравнения",
}
# DEF-M13-001: the status of a quote of a non-approved document the reader allowed — said next to the quote.
UNAPPROVED_LABEL = {"draft": "черновик", "in_review": "на рассмотрении", "deprecated": "устаревший документ"}
# The old answer path's wording (services/assistant.py), so both paths warn alike (M13.1 R3: no raw status values).
DRAFT_WARNING = DRAFT_SOURCES_WARNING
DEPRECATED_WARNING = DEPRECATED_SOURCES_WARNING
GAP_LABEL = {
    "missing_in_visible_kb": "Нет в доступной базе",
    "ambiguous": "Неоднозначно",
    "conflicting": "Противоречиво",
    "not_checked": "Не проверялось",
}


def _contains(excerpt: str | None, quote: str | None) -> bool:
    return bool(quote) and " ".join((quote or "").split()) in " ".join((excerpt or "").split())


def _same_place(citation: Citation, item: EvidenceItem) -> bool:
    """A repeated quote is the same document AND the same section: the same words under another heading are another
    place of evidence (principle 4), never merged away."""
    return citation.document_id == item.document_id and (citation.section or "") == (item.section or "")


# The analyst's assessment of a source document (KnowledgeService.source_actuality; docs/DOCUMENT_ACTUALITY.md §5).
ActualityLookup = Callable[[DocumentRecord], SourceActuality | None]


def citation_for(
    item: EvidenceItem,
    snapshot: KnowledgeSnapshot,
    ref: int,
    actuality: ActualityLookup | None = None,
    laid_out: Callable[[str], bool] | None = None,
) -> Citation | None:
    doc = snapshot.get(item.document_id or "")
    if doc is None or item.quote is None:
        return None
    anchor = item.section_anchor
    return Citation(
        ref=ref,
        source_type=doc.source,
        document_id=doc.id,
        title=doc.title,
        source_uri=doc.source_uri,
        revision=doc.revision,
        status=doc.status,
        section=item.section,
        section_anchor=anchor,
        excerpt=item.quote,
        retrieved_at=datetime.now(UTC),
        is_demo=doc.is_demo,
        app_path=f"/documents/{doc.id}" + (f"#{anchor}" if anchor else ""),
        source_kind="gitlab_approved" if doc.source == "gitlab" else "local_markdown",
        source_id=f"{doc.source}:{doc.id}",
        fragment_id=anchor,
        # M14.1 PF-04: a body whose layout did not finish within the deadline keeps its plain excerpt
        excerpt_parts=(
            excerpt_display((doc.body, anchor), item.quote)
            if laid_out is None or laid_out(doc.body)
            else None
        ),
        actuality=actuality(doc) if actuality is not None else None,
    )


ELIGIBILITY_LABEL = {
    "verified": "подтверждена: объявлена в утверждённом документе",
    "declared_unapproved": "объявлена в неутверждённом документе — не подтверждённое знание",
    "historical": "историческая: объявлена в устаревшем документе",
}


# M14.1 GR-16 (T08): a reference is connectivity — it is never «подтверждена», only said where it was written
REFERENCE_LABEL = {
    "verified": "ссылка из утверждённого документа",
    "declared_unapproved": "ссылка из неутверждённого документа",
    "historical": "ссылка из устаревшего документа",
}
GRAPH_NAME = {"entity": "граф сущностей", "document": "граф документов"}


def _path_header(path: PathInfo, names: dict[str, str], *, cut: bool) -> str:
    """M14.1 (order §9.2, GR-01/GR-02/GR-10/GR-11): the header of one path — its number, graph, meaning and direction,
    admission, and (once per search) how many paths the search cut."""
    a = names.get(path.nodes[0], path.nodes[0]) if path.nodes else "?"
    b = names.get(path.nodes[-1], path.nodes[-1]) if path.nodes else "?"
    if path.meaning == "data_flow":
        meaning = f"поток данных{' в обратном направлении' if path.reverse else ''}: из {a} в {b}"
    elif path.meaning == "dependency":
        meaning = f"зависимость: {a} зависит от {b} через цепочку «зависит от» (это не поток данных)"
    else:
        meaning = (
            f"связность: {a} и {b} связаны цепочкой объявленных связей — это не поток данных и не зависимость"
        )
    if path.confirmed and path.meaning == "connected":  # connectivity is never «подтверждена» (GR-16)
        admission = "все связи объявлены в утверждённых документах"
    elif path.confirmed:
        admission = "подтверждён: все связи объявлены в утверждённых документах"
    elif path.eligibility == "historical":
        admission = "не подтверждён: в пути есть связь из устаревшего документа"
    else:
        admission = "не подтверждён: в пути есть связь из неутверждённого документа"
    line = f"Путь {path.number} · {GRAPH_NAME[path.graph]} · {meaning} · {admission}"
    if cut and path.found is not None and path.found > path.shown:
        line += f" · показаны {path.shown} из {path.found} кратчайших путей"
    elif cut and set(path.truncation) - {"path_count_limit"}:
        line += " · обход остановлен на пределе: другие пути не исключены"
    return line + " — цепочка объявленных связей; путь не означает причинность и не является новой связью:"


def _m14_link_line(link: LinkInfo) -> str:
    """An M14 link: the declared arrow with its predicate, eligibility, declaring documents and the data direction."""
    names = {
        link.source: f"«{link.source_label or link.source}»",
        link.target: f"«{link.target_label or link.target}»",
    }
    predicate = link.label or link.relation
    if link.graph == "document" and not link.declared:
        predicate = f"{link.relation} — ссылка, а не объявленная зависимость"
    line = f"{names[link.source]} —{predicate}→ {names[link.target]}"
    if link.eligibility:
        reference = link.graph == "document" and link.relation == "references"
        line += f" · {(REFERENCE_LABEL if reference else ELIGIBILITY_LABEL)[link.eligibility]}"
    if link.declared_in:
        line += f" ({', '.join(link.declared_in)})"
    if link.flow_from and link.flow_to:
        line += f" · данные идут: {names.get(link.flow_from, link.flow_from)} → {names.get(link.flow_to, link.flow_to)}"
    return line


def compose(
    result: WorkflowResult,
    *,
    snapshot: KnowledgeSnapshot,
    synthesis: AskResponse | None,
    system_facts: list[SystemFact] | None = None,
    excluded: list[ExcludedSource],
    unknowns: list[str],
    notes: list[str],
    skill: SkillRef | None,
    mode: str,
    instructions_version: str | None,
    generation: str | None,
    actuality: ActualityLookup | None = None,
    laid_out: Callable[[str], bool] | None = None,
) -> AskResponse:
    citations: list[Citation] = []
    narrative = ""
    if synthesis is not None and synthesis.confidence != "insufficient_evidence" and synthesis.citations:
        narrative = synthesis.answer.strip()
        citations = list(synthesis.citations)
    ref_of: dict[str, int] = {}
    for item in result.evidence:
        if item.kind not in QUOTE_KINDS:
            continue
        # M13.1 R4 (principle 3): the same evidence is one citation — the model cited the verified sentence inside a
        # longer excerpt (kept as cited), or a part of it (the citation then shows the whole verified sentence, which
        # still contains what the model cited)
        same = next(
            (c for c in citations if _same_place(c, item) and _contains(c.excerpt, item.quote)),
            None,
        )
        if same is not None:
            ref_of[item.id] = same.ref
            continue
        index = next(
            (n for n, c in enumerate(citations) if _same_place(c, item) and _contains(item.quote, c.excerpt)),
            None,
        )
        if (
            index is not None
            and (whole := citation_for(item, snapshot, citations[index].ref, actuality, laid_out)) is not None
        ):
            citations[index] = whole
            ref_of[item.id] = whole.ref
            continue
        citation = citation_for(item, snapshot, len(citations) + 1, actuality, laid_out)
        if citation is not None:
            citations.append(citation)
            ref_of[item.id] = citation.ref

    # A quote of a non-approved document carries its status wherever it is referenced (DEF-M13-001).
    unapproved_status = {
        e.id: UNAPPROVED_LABEL.get(e.status or "", e.status or "статус неизвестен")
        for e in result.evidence
        if e.kind == "unapproved_quote"
    }

    def ref(evidence_id: str) -> str:
        label = unapproved_status.get(evidence_id)
        return f"[{ref_of[evidence_id]}]" + (f" ({label})" if label else "")

    lines: list[str] = []
    if narrative:
        lines += [narrative, ""]
    # M14.1 ER-02: the model's text was checked against the quotes; what the quotes deny or do not say is listed
    check = result.narrative if narrative else None
    issues = [s for s in check.sentences if s.verdict in ("contradicted", "unsupported")] if check else []
    if issues:
        lines.append("Проверка текста ответа по цитатам — не подтверждается:")
        for sentence in issues:
            refs = ", ".join(ref(i) for i in sentence.evidence_ids if i in ref_of)
            why = (
                f"противоречит цитатам {refs}"
                if sentence.verdict == "contradicted" and refs
                else (
                    "противоречит цитатам"
                    if sentence.verdict == "contradicted"
                    else "цитаты этого не говорят"
                )
            )
            who = " (оценка модели при проверке, не доказательство)" if sentence.checked_by == "model" else ""
            lines.append(f"— «{sentence.text.rstrip(' .')}» — {why}{who}.")
        lines.append("")
    facts = [e for e in result.evidence if e.kind == "verified_fact" and e.id in ref_of]
    unapproved = [e for e in result.evidence if e.kind == "unapproved_quote" and e.id in ref_of]
    outline = result.outline
    if outline is not None:
        lines.append(
            f"План документа по шаблону «{outline.template_id}» v{outline.template_version}"
            + (f": «{outline.title}»" if outline.title else "")
            + " (предложение; решение принимает человек):"
        )
        for section in outline.sections:
            need = "обязательный" if section.required else "необязательный"
            refs = ", ".join(ref(i) for i in section.evidence_ids if i in ref_of)
            if section.state == "evidenced" and refs:
                state = f"есть подтверждение {refs}"
            else:
                state = "нет доказательств — " + "; ".join(section.missing or ["заполнит автор"])
            lines.append(f"— {section.heading} ({need}): {state}.")
        lines.append(
            "Владелец, статус, важность (T1–T4), типизированные связи и проект GitLab в предложении не заданы: "
            "их указывают люди при проверке черновика."
        )
        lines.append("")
    if facts:
        lines.append("Проверенные факты (дословно из документов):")
        for e in facts:
            where = f", раздел «{e.section}»" if e.section else ""
            lines.append(f"[{ref_of[e.id]}] «{e.quote}» — {e.title} ({e.document_id}){where}.")
    if unapproved:
        if facts:
            lines.append("")
        lines.append(
            "Цитаты неутверждённых документов (вы включили их в поиск; дословно, но это не утверждённое знание):"
        )
        for e in unapproved:
            where = f", раздел «{e.section}»" if e.section else ""
            lines.append(
                f"[{ref_of[e.id]}] «{e.quote}» — {e.title} ({e.document_id}){where} — {unapproved_status[e.id]}."
            )
    text_claims = [c for c in result.claims if not c.derivation_edge_ids]  # M14 graph claims: shown as links
    if text_claims:
        lines += ["", "Утверждения (разобраны сервером из цитат):"]
        for claim in text_claims:
            refs = f" [{ref_of[claim.evidence_id]}]" if claim.evidence_id in ref_of else ""
            status = unapproved_status.get(claim.evidence_id)
            source = f"{claim.document_id}, {status}" if status else claim.document_id
            label = PREDICATE_LABEL.get(claim.predicate, claim.predicate)
            value = value_label(claim.predicate, claim.value)
            if claim.negated:
                mark = f"отрицание — «{value}» не утверждается"
            elif claim.conditional:
                mark = f"«{value}» — условие, гипотеза, а не установленный факт"
            else:
                mark = f"«{value}»"
            if claim.subject is None:
                about = ", ".join(claim.candidates)
                subject = f"субъект не определён однозначно{f' ({about})' if about else ''}"
            else:
                subject = claim.subject
            mentioned = (
                f"; {', '.join(claim.mentions)} — упоминание, а не субъект утверждения"
                if claim.mentions
                else ""
            )
            lines.append(f"— {subject} · {label}: {mark} ({source}){refs}{mentioned}.")
    if result.links:
        lines += ["", "Связи (граф знаний по вашему снимку базы):"]
        via_label = {"inline": "WikiLink", "related_ids": "related_ids", "typed": "метаданные"}
        current_path: str | None = None
        paths = {p.path_id: p for p in result.paths}
        shown_names = {
            end: f"«{label or end}»"
            for link in result.links
            for end, label in ((link.source, link.source_label), (link.target, link.target_label))
        }
        searches: set[tuple[object, ...]] = set()  # a cut is said once per search, on its first path
        for link in result.links:
            link_ref = f" {ref(link.evidence_id)}" if link.evidence_id and link.evidence_id in ref_of else ""
            if link.edge_id is not None:  # M14: a stored edge with its declaration and eligibility
                if link.direction == "path" and link.path_id != current_path:
                    current_path = link.path_id
                    path = paths.get(link.path_id or "")
                    if path is not None:
                        search = (path.graph, path.asked_from, path.asked_to, path.found, path.shown)
                        lines.append(_path_header(path, shown_names, cut=search not in searches))
                        searches.add(search)
                    else:
                        lines.append(
                            f"Путь {link.path} — цепочка объявленных связей; путь не означает причинность и не "
                            "является новой связью:"
                        )
                lines.append(f"— {_m14_link_line(link)}{link_ref}.")
                continue
            if link.declared:
                kind = f"{link.relation} — типизированная связь, объявлена людьми в метаданных"
            else:
                via = ", ".join(via_label.get(v, v) for v in link.via) or "ссылка"
                kind = f"references ({via}) — ссылка, а не объявленная зависимость"
            lines.append(f"— {link.source} → {link.target} · {kind}{link_ref}.")
        for path in result.paths:
            if not path.complete:  # M14.1 GR-03: a path that lost an edge is not a path any more
                lines.append(
                    f"Не подтверждён целиком: путь {path.number} ({GRAPH_NAME[path.graph]}) — часть его связей "
                    "изменилась во время ответа; оставшиеся связи показаны выше как отдельные факты, а не как путь."
                )
        incoming: dict[str, list[str]] = {}
        for link in result.links:
            if link.direction == "in" and link.graph == "document":
                incoming.setdefault(link.target, []).append(link.source)
        for target, sources in incoming.items():
            lines.append(
                f"На {target} ссылаются: {', '.join(dict.fromkeys(sources))} — при изменении {target} их стоит проверить."
            )
        if not any(link.declared for link in result.links):
            lines.append(
                "Объявленных типизированных связей (depends_on, consumes, produces, maps_to …) среди показанных нет: "
                "все они — ссылки (references). Ссылка не является доказательством зависимости и не подтверждает "
                "происхождение данных."
            )
    if result.derived_flows:
        lines += [
            "",
            "Потоки данных — вывод сервера из двух объявленных связей (читает из + записывает в), а не отдельная "
            "связь графа:",
        ]
        for flow in result.derived_flows:
            names = [
                f"«{flow.source_label or flow.source}»",
                f"«{flow.via_label or flow.via}»",
                f"«{flow.target_label or flow.target}»",
            ]
            unconfirmed = (
                f" · {ELIGIBILITY_LABEL[flow.eligibility]}" if flow.eligibility != "verified" else ""
            )
            lines.append(f"— {names[0]} → {names[1]} → {names[2]}{unconfirmed}.")
    inferences = [e for e in result.evidence if e.kind == "inference"]
    if inferences:
        lines += ["", "Выводы сервера (из проверенных фактов):"]
        lines += [f"— {e.statement}" for e in inferences]
    if result.conflicts:
        lines += ["", "Сравнение утверждений:"]
        for conflict in result.conflicts:
            refs = ", ".join(ref(i) for i in conflict.evidence_ids if i in ref_of)
            lines.append(
                f"— {CONFLICT_LABEL[conflict.classification]}: {conflict.explanation} {refs}".rstrip()
            )
        if any(c.classification == "real" for c in result.conflicts):
            lines.append(f"  {result.conflicts[0].resolution}")
    if result.gaps:
        lines += ["", "Пробелы (в доступной вам базе SKH):"]
        for gap in result.gaps:
            where = f" ({gap.document_id})" if gap.document_id else ""
            refs = ", ".join(ref(i) for i in gap.evidence_ids if i in ref_of)
            lines.append(
                f"— {GAP_LABEL[gap.category]}: {gap.topic}{where} — {gap.explanation} {refs}".rstrip()
            )
        lines.append(
            "Пробелы относятся к доступной вам базе SKH: «нет здесь» не означает «нет в банке» — Confluence и другие "
            "системы банка этим процессом не проверялись."
        )
    if unknowns:
        lines += ["", "Не найдено:"]
        lines += [f"— {u}" for u in dict.fromkeys(unknowns)]
    if excluded:
        lines += ["", "Не использовано как подтверждение:"]
        lines += [f"— {x.title} ({x.document_id}): {x.reason}." for x in excluded]
    if result.next_actions:
        lines += ["", "Что можно сделать дальше:"]
        lines += [f"— {a.label}" for a in result.next_actions]
    if result.scope is not None:
        not_checked = ", ".join(result.scope.not_checked)
        lines += ["", f"Область проверки: {result.scope.checked}. Не проверялось: {not_checked}."]
    note = STATE_NOTES.get(result.state)
    status_warnings = [
        *([DRAFT_WARNING] if any(e.status in ("draft", "in_review") for e in unapproved) else []),
        *([DEPRECATED_WARNING] if any(e.status == "deprecated" for e in unapproved) else []),
    ]
    # The analyst's notes are recomputed over THIS answer's citations: a synthesis note may name a source the composed
    # answer does not show, or under another number.
    synthesis_notes = set(actuality_warnings(list(synthesis.citations))) if synthesis else set()
    synthesis_warnings = [w for w in (synthesis.warnings if synthesis else []) if w not in synthesis_notes]
    warnings = list(
        dict.fromkeys(
            [
                *synthesis_warnings,
                *status_warnings,
                *actuality_warnings(citations),
                *([note] if note else []),
                *notes,
                *([NARRATIVE_ISSUES_WARNING] if issues else []),
                *(
                    [NARRATIVE_SKIPPED_WARNING if check.review == "skipped" else NARRATIVE_UNCHECKED_WARNING]
                    if check is not None and check.state == "unchecked"
                    else []
                ),
            ]
        )
    )
    confidence: Confidence
    if not facts and not unapproved and not result.links and outline is None:
        confidence = "insufficient_evidence"
    elif (
        result.state == "completed"
        and not unapproved
        and not unknowns
        and (synthesis is None or synthesis.confidence == "supported")
        and not issues  # M14.1 ER-02: a text the quotes deny is never «supported»
        and (outline is None or all(s.state == "evidenced" for s in outline.sections))
    ):
        confidence = "supported"
    else:
        confidence = "partial"
    if not facts and unapproved:
        lines.insert(
            0,
            "Подтверждений из утверждённых документов нет: ниже — только цитаты неутверждённых документов, "
            "которые вы включили в поиск.\n",
        )
    elif not facts and not narrative and not result.links and outline is None:
        lines.insert(
            0, "Недостаточно данных: проверенных утверждений по вопросу в доступных документах нет.\n"
        )
    return AskResponse(
        answer="\n".join(lines).strip(),
        mode=mode,
        confidence=confidence,
        citations=citations,
        warnings=warnings,
        excluded_sources=excluded,
        index_generation=generation,
        instructions_version=instructions_version,
        skill=skill,
        system_facts=system_facts or [],
        workflow=result,
    )
