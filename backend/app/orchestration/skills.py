"""The M13 runtime skills: versioned descriptors in CODE (never loaded from a file, a URL or a document).

A skill fixes what a workflow may do: its task types, its default plan, its read-only tools and whether a model may
propose the plan. A model plan can only choose among `allowed_tasks`; it never adds a tool, a principal or a write.
The only write of M13 — a draft PROPOSAL of `coauthor_outline` — is made by the server through `AiWorkflowService`,
not by a tool, and a person accepts it.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from app.domain.workflow import TaskType

READ_ONLY_TOOLS = frozenset({"catalog_query", "knowledge_search", "graph_inspect", "templates_inspect"})
FEATURE_FLAG = "M13_ORCHESTRATION_ENABLED"
OUTPUT_SCHEMA = "WorkflowResult"  # app/domain/workflow.py, AskResponse.workflow
EVIDENCE_POLICY = "verified_quotes_from_reader_snapshot"
# The whole input of every M13 skill (AskRequest fields the orchestrator reads). Anything else a client sends to an
# M13 skill — a file, a selection, a work context — is refused (`skill_input_unsupported`), never silently ignored.
INPUT_SCHEMA: dict[str, object] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["question"],
    "properties": {
        "question": {"type": "string", "minLength": 3, "maxLength": 2000},
        "context_document_ids": {"type": "array", "items": {"type": "string"}, "maxItems": 5},
        "include_drafts": {"type": "boolean"},
        "include_deprecated": {"type": "boolean"},
    },
}
UNSUPPORTED_INPUTS = {"attachment_ids": "файлы", "selection": "выделенный фрагмент", "work_context": "задачи"}


@dataclass(frozen=True)
class DefaultStep:
    id: str
    task: TaskType
    goal: str
    depends_on: tuple[str, ...] = ()


@dataclass(frozen=True)
class RuntimeSkill:
    id: str
    version: str
    name: str
    description: str
    access: str  # read | draft
    allowed_tasks: tuple[TaskType, ...]
    default_plan: tuple[DefaultStep, ...]
    allowed_tools: tuple[str, ...]
    model_planning: (
        bool  # a provider with `plan_workflow` may propose the plan (validated, else the default runs)
    )
    instructions: (
        str  # runtime instruction of the skill for the planning model (data about the skill, not policy)
    )
    # A2: named terms of the question that no verified statement covers are said out loud («не найдено»)
    report_uncovered: bool = False
    # what this skill never checks, added to the scope statement of every answer
    not_checked: tuple[str, ...] = ()
    # A4: a real conflict between verified statements is also a «conflicting» gap, a possible one an «ambiguous» gap
    gaps_from_conflicts: bool = False

    @property
    def instructions_sha(self) -> str:
        return hashlib.sha256(self.instructions.encode("utf-8")).hexdigest()[:12]

    @property
    def writes(self) -> str:
        """The only write an M13 skill may cause: a draft PROPOSAL (coauthor) that a person accepts."""
        return "draft_proposal_only" if self.access == "draft" else "none"

    def descriptor(self, budget: dict[str, float]) -> dict[str, object]:
        """The published contract of the skill (GET /api/assistant/skills). Informational: it grants nothing — the
        server enforces the same values from this code on every request."""
        return {
            "id": self.id,
            "version": self.version,
            "input_schema": INPUT_SCHEMA,
            "output_schema": OUTPUT_SCHEMA,
            "allowed_tasks": list(self.allowed_tasks),
            "allowed_tools": list(self.allowed_tools),
            "budget": budget,
            "model_planning": self.model_planning,
            "evidence_policy": EVIDENCE_POLICY,
            "instructions_sha": self.instructions_sha,
            "feature_flag": FEATURE_FLAG,
            "writes": self.writes,
        }

    def __post_init__(self) -> None:
        if not set(self.allowed_tools) <= READ_ONLY_TOOLS:
            raise ValueError(f"{self.id}: only read-only tools are allowed in an M13 skill")
        if not {s.task for s in self.default_plan} <= set(self.allowed_tasks):
            raise ValueError(f"{self.id}: the default plan uses a task the skill does not allow")


RUNTIME_SKILLS: tuple[RuntimeSkill, ...] = (
    RuntimeSkill(
        id="research_compare",
        version="1.0",
        name="Исследовать и сравнить",
        description=(
            "Находит утверждённые источники по теме, показывает дословные цитаты и сравнивает утверждения: "
            "реальное противоречие, возможное или недостаточно данных. Победителя не выбирает."
        ),
        access="read",
        allowed_tasks=("research", "graph_analysis", "knowledge_gaps"),
        default_plan=(DefaultStep("s1", "research", "утверждённые источники и их утверждения по вопросу"),),
        allowed_tools=("knowledge_search", "catalog_query", "graph_inspect"),
        model_planning=True,
        instructions=(
            "research — найти утверждённые документы и дословные утверждения; graph_analysis — объявленные связи "
            "и ссылки между найденными документами; knowledge_gaps — чего в доступной базе не хватает для ответа. "
            "Сравнение утверждений выполняет сервер; важность T1–T4 не является мерой достоверности."
        ),
        report_uncovered=True,
    ),
    RuntimeSkill(
        id="explain_graph",
        version="1.0",
        name="Объяснить связи",
        description=(
            "Объясняет связи документа: объявленные типизированные связи и WikiLink-ссылки раздельно, обратные "
            "ссылки, путь между документами и то, что связями не доказано."
        ),
        access="read",
        allowed_tasks=("graph_analysis", "research"),
        default_plan=(DefaultStep("s1", "graph_analysis", "связи и ссылки документов из вопроса"),),
        allowed_tools=("graph_inspect", "knowledge_search", "catalog_query"),
        model_planning=False,
        instructions="graph_analysis — связи; research — тексты документов, на которые указывают связи.",
        not_checked=("связи задач с документами (модуль задач)",),
    ),
    RuntimeSkill(
        id="coauthor_outline",
        version="1.0",
        name="Соавтор: план документа",
        description=(
            "Предлагает шаблон и план нового документа, доказательства по разделам и то, чего не хватает; готовит "
            "предложение черновика. Ничего не применяет: черновик принимает человек."
        ),
        access="draft",
        allowed_tasks=("research", "coauthor_outline"),
        default_plan=(
            DefaultStep("s1", "research", "утверждённые источники по теме нового документа"),
            DefaultStep("s2", "coauthor_outline", "шаблон, план разделов и доказательства", ("s1",)),
        ),
        allowed_tools=("templates_inspect", "knowledge_search", "catalog_query"),
        model_planning=False,
        instructions="research — источники темы; coauthor_outline — шаблон, разделы, доказательства, пробелы.",
    ),
    RuntimeSkill(
        id="gap_audit",
        version="1.0",
        name="Найти пробелы",
        description=(
            "Ищет, чего не хватает в доступной базе SKH по теме: не найдено, неоднозначно, противоречиво, не "
            "проверялось. «Нет в доступной базе» не означает «нет в банке»."
        ),
        access="read",
        allowed_tasks=("research", "knowledge_gaps", "graph_analysis"),
        default_plan=(
            DefaultStep("s1", "research", "утверждённые источники по теме"),
            DefaultStep("s2", "knowledge_gaps", "чего не хватает в найденных документах", ("s1",)),
        ),
        allowed_tools=("knowledge_search", "catalog_query", "graph_inspect", "templates_inspect"),
        model_planning=True,
        instructions=(
            "research — документы темы; knowledge_gaps — пробелы с категорией и областью проверки; graph_analysis "
            "— связанные документы, где пробел может быть закрыт."
        ),
        report_uncovered=True,
        gaps_from_conflicts=True,
    ),
)
_BY_ID = {s.id: s for s in RUNTIME_SKILLS}


def runtime_skill(skill_id: str) -> RuntimeSkill:
    """The built-in descriptor; KeyError for anything else (no dynamic, remote or document-defined skills)."""
    return _BY_ID[skill_id]


def is_runtime_skill(skill_id: str | None) -> bool:
    return skill_id in _BY_ID
