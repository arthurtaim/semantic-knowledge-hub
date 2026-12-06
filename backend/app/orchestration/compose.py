"""The answer of a workflow: the validated narrative of the existing answer pipeline (optional) + the server's typed
sections (verified facts, conflicts, gaps, unknowns, excluded sources, scope). Every citation is a verified quote."""

from __future__ import annotations

from datetime import UTC, datetime

from app.adapters.knowledge.base import KnowledgeSnapshot
from app.domain.models import AskResponse, Citation, Confidence, ExcludedSource, SkillRef
from app.domain.workflow import EvidenceItem, WorkflowResult
from app.services.assistant import excerpt_display

STATE_NOTES = {
    "completed_partial": "Процесс выполнен частично: часть шагов не завершена (подробности в шагах).",
    "budget_exhausted": "Бюджет процесса исчерпан: показано то, что успели проверить.",
    "cancelled": "Процесс остановлен.",
    "stale_snapshot": "Документ изменился во время проверки: цитаты старой ревизии не показаны как факты.",
    "tool_error": "Инструмент недоступен: проверка выполнена не полностью.",
    "model_unavailable": "Модель недоступна: ответ составлен сервером по проверенным фрагментам.",
}
CONFLICT_LABEL = {
    "real": "Реальное противоречие",
    "possible": "Возможное противоречие",
    "insufficient_evidence": "Недостаточно данных для сравнения",
}
GAP_LABEL = {
    "missing_in_visible_kb": "Нет в доступной базе",
    "ambiguous": "Неоднозначно",
    "conflicting": "Противоречиво",
    "not_checked": "Не проверялось",
}


def citation_for(item: EvidenceItem, snapshot: KnowledgeSnapshot, ref: int) -> Citation | None:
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
        excerpt_parts=excerpt_display((doc.body, anchor), item.quote),
    )


def compose(
    result: WorkflowResult,
    *,
    snapshot: KnowledgeSnapshot,
    synthesis: AskResponse | None,
    excluded: list[ExcludedSource],
    unknowns: list[str],
    notes: list[str],
    skill: SkillRef | None,
    mode: str,
    instructions_version: str | None,
    generation: str | None,
) -> AskResponse:
    citations: list[Citation] = []
    narrative = ""
    if synthesis is not None and synthesis.confidence != "insufficient_evidence" and synthesis.citations:
        narrative = synthesis.answer.strip()
        citations = list(synthesis.citations)
    ref_of: dict[str, int] = {}
    for item in result.evidence:
        if item.kind != "verified_fact":
            continue
        same = next(
            (
                c
                for c in citations
                if c.document_id == item.document_id and (c.excerpt or "").strip() == item.quote
            ),
            None,
        )
        if same is not None:
            ref_of[item.id] = same.ref
            continue
        citation = citation_for(item, snapshot, len(citations) + 1)
        if citation is not None:
            citations.append(citation)
            ref_of[item.id] = citation.ref

    lines: list[str] = []
    if narrative:
        lines += [narrative, ""]
    facts = [e for e in result.evidence if e.kind == "verified_fact" and e.id in ref_of]
    if facts:
        lines.append("Проверенные факты (дословно из документов):")
        for e in facts:
            where = f", раздел «{e.section}»" if e.section else ""
            lines.append(f"[{ref_of[e.id]}] «{e.quote}» — {e.title} ({e.document_id}){where}.")
    inferences = [e for e in result.evidence if e.kind == "inference"]
    if inferences:
        lines += ["", "Выводы сервера (из проверенных фактов):"]
        lines += [f"— {e.statement}" for e in inferences]
    if result.conflicts:
        lines += ["", "Сравнение утверждений:"]
        for conflict in result.conflicts:
            refs = ", ".join(f"[{ref_of[i]}]" for i in conflict.evidence_ids if i in ref_of)
            lines.append(
                f"— {CONFLICT_LABEL[conflict.classification]}: {conflict.explanation} {refs}".rstrip()
            )
        if any(c.classification == "real" for c in result.conflicts):
            lines.append(f"  {result.conflicts[0].resolution}")
    if result.gaps:
        lines += ["", "Пробелы:"]
        for gap in result.gaps:
            where = f" ({gap.document_id})" if gap.document_id else ""
            lines.append(f"— {GAP_LABEL[gap.category]}: {gap.topic}{where} — {gap.explanation}")
    if unknowns:
        lines += ["", "Не найдено:"]
        lines += [f"— {u}" for u in dict.fromkeys(unknowns)]
    if excluded:
        lines += ["", "Не использовано как подтверждение:"]
        lines += [f"— {x.title} ({x.document_id}): {x.reason}." for x in excluded]
    if result.scope is not None:
        not_checked = ", ".join(result.scope.not_checked)
        lines += ["", f"Область проверки: {result.scope.checked}. Не проверялось: {not_checked}."]
    note = STATE_NOTES.get(result.state)
    warnings = list(
        dict.fromkeys([*(synthesis.warnings if synthesis else []), *([note] if note else []), *notes])
    )
    confidence: Confidence
    if not facts:
        confidence = "insufficient_evidence"
    elif result.state == "completed" and (synthesis is None or synthesis.confidence == "supported"):
        confidence = "supported"
    else:
        confidence = "partial"
    if not facts and not narrative:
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
        workflow=result,
    )
