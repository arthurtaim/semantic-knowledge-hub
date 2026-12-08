import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import { api, type ApiError } from "../api/client";
import type {
  DocumentActuality,
  DocumentDetail,
  DocumentLinks,
  DocumentPublicationStatus,
  ProposalList,
  ProposalSummary,
} from "../api/types";
import { ActualityDialog, ActualityHistorySection, ActualityMark, ActualityNotice } from "../components/Actuality";
import { ApplyTemplatePanel } from "../components/ApplyTemplate";
import { isEditable } from "../components/ComposerPalette";
import {
  ASSISTANT_PANEL_ID,
  DocumentAssistantPanel,
  manualProposalHref,
  useDocumentAssistant,
} from "../components/DocumentAssistant";
import { DocumentDetails, SourceLocation } from "../components/DocumentDetails";
import { DocumentLinksPanel } from "../components/DocumentLinks";
import { DocumentTasksPanel } from "../components/work/DocumentTasks";
import { PublicationSection } from "../components/DocumentPublication";
import { ErrorState, Loading, Notice } from "../components/Feedback";
import { DecisionHistorySection } from "../components/DecisionHistory";
import { CONFIRM_FRESHNESS_LABEL } from "../components/DocumentFreshness";
import { FreshnessConfirmDialog } from "../components/FreshnessConfirmDialog";
import { ImportanceDialog } from "../components/ImportanceDialog";
import { ImportanceMark } from "../components/ImportanceMark";
import { ProposalStateLabel } from "../components/ProposalState";
import { SafeHtml } from "../components/SafeHtml";
import { SelectionToolbar, type SelectionAction } from "../components/SelectionToolbar";
import { StaleMark } from "../components/StaleMark";
import { When } from "../components/When";
import { WikiLinkPreviewArea } from "../components/WikiLinkPreview";
import { PageToolbar } from "../components/shell/PageToolbar";
import { SidePanel, useSidePanelMode } from "../components/shell/SidePanel";
import { buttonClass, IconButton } from "../components/ui/Button";
import { Icon } from "../components/ui/Icon";
import { Menu, type MenuItem } from "../components/ui/Popover";
import { StatusMark } from "../components/ui/StatusMark";
import { canAsk } from "../lib/aiMode";
import {
  formatDate,
  formatDateTime,
  OPERATION_LABEL,
  pluralRu,
  REVIEW_LABEL,
  shortRevision,
  SOURCE_LABEL,
  TYPE_LABEL,
} from "../lib/labels";
import { placeOf, type TreeIndex } from "../lib/docTree";
import { ACTUALITY_LABEL } from "../lib/actuality";
import { canConfirmFreshness } from "../lib/freshness";
import { importanceLabel } from "../lib/importance";
import type { Crumb } from "../lib/routes";
import { blockOf, clearQuoteMark, findQuote, markQuote, occurrenceAt, plainText, readQuoteTarget } from "../lib/quoteLink";
import { captureSelection, clearSelectionMark, markSelection, type CapturedSelection } from "../lib/selection";
import { useSession } from "../lib/session";
import { useDocumentTree } from "../lib/useDocumentTree";
import { readPreference, writePreference } from "../lib/storage";
import { onTabListKeyDown } from "../lib/tabs";
import { QualityReviewSection } from "../components/QualityReviewSection";
import { useAsync } from "../lib/useAsync";

/** The segments of a document (docs/ui-v2/specs/03_SCREENS.md §3; «Проверка качества» — M12-G3, behind its feature). */
export type DocumentView = "text" | "links" | "history" | "quality" | "raw";

const VIEWS: { value: DocumentView; label: string }[] = [
  { value: "text", label: "Текст" },
  { value: "links", label: "Связи" },
  { value: "history", label: "История" },
  { value: "quality", label: "Проверка качества" },
  { value: "raw", label: "Markdown" },
];

/** Anchors of blocks that live in a segment other than «Текст» (a link to them opens that segment). */
const VIEW_BY_HASH: Record<string, DocumentView> = {
  "doc-links": "links",
  publication: "history",
  "doc-history": "history",
  "doc-raw": "raw",
  "doc-quality": "quality",
};

function viewForHash(hash: string): DocumentView {
  return VIEW_BY_HASH[decodeURIComponent(hash.replace(/^#/, ""))] ?? "text";
}

/**
 * The right panel of the document: «Сведения» or the document assistant (⌘J / Ctrl+J, the toolbar toggle) —
 * one right panel at a time.
 */
export type DocumentPanel = "details" | "assistant";

/** Whether the reader left the assistant panel open (per browser; only a docked panel reopens by itself). */
export const ASSISTANT_OPEN_KEY = "skh.document.assistant";
/** The same for «Сведения»: one right panel at a time, so at most one of the two keys is set. */
export const DETAILS_OPEN_KEY = "skh.document.details";

/** The right panel the reader left open (the assistant only while it can be asked). */
function rememberedPanel(aiOn: boolean): DocumentPanel | null {
  if (aiOn && readPreference(ASSISTANT_OPEN_KEY) === "1") return "assistant";
  if (readPreference(DETAILS_OPEN_KEY) === "1") return "details";
  return null;
}

/** «Не оценён»: the page's assessment until the document (or a save in the dialog) says otherwise. */
const UNREVIEWED: DocumentActuality = {
  status: "unreviewed",
  comment: null,
  author: null,
  author_name: null,
  updated_at: null,
  assessed_revision: null,
  previous_revision: false,
  version: 0,
};

/** ⌘J / Ctrl+J on any keyboard layout (the key code: «о» on a Russian layout is KeyJ). */
export function isAssistantShortcut(event: KeyboardEvent): boolean {
  return (event.metaKey || event.ctrlKey) && !event.altKey && !event.shiftKey && (event.code === "KeyJ" || event.key.toLowerCase() === "j");
}

/** The floating bar over a selection (design-04): skills `explain`, `find_related`, `improve_section`. */
const SELECTION_SKILLS: { id: string; label: string }[] = [
  { id: "explain", label: "Объяснить" },
  { id: "find_related", label: "Найти связанные" },
  { id: "improve_section", label: "Предложить правку" },
];

async function loadDocument(id: string): Promise<{ doc: DocumentDetail; proposals: ProposalList }> {
  const [doc, proposals] = await Promise.all([api.document(id), api.drafts({ document_id: id })]);
  return { doc, proposals };
}

/** Distinct documents this one links to or is linked from (only those the reader can see). */
export function linkedDocumentCount(links: DocumentLinks): number {
  return new Set([...links.outgoing.map((l) => l.target.document_id), ...links.backlinks.map((l) => l.source.document_id)])
    .size;
}

interface LinksState {
  data: DocumentLinks | null;
  error: ApiError | null;
  loading: boolean;
}

/** The facts under the title (design-04); everything else is in «Сведения». */
function DocumentProperties({
  doc,
  actuality,
  links,
  onShowLinks,
  onShowDetails,
  onShowActuality,
}: {
  doc: DocumentDetail;
  actuality: DocumentActuality;
  links: LinksState;
  onShowLinks: () => void;
  onShowDetails: () => void;
  onShowActuality: () => void;
}) {
  const count = links.data ? linkedDocumentCount(links.data) : null;
  const unresolved = links.data?.unresolved.length ?? 0;
  return (
    <div className="doc-props-wrap">
      <dl className="doc-props">
        <div>
          <dt>Владелец</dt>
          <dd className={doc.owner_missing ? "flag" : undefined}>{doc.owner_missing ? `не назначен (${doc.owner})` : doc.owner}</dd>
        </div>
        <div>
          <dt>Раздел</dt>
          <dd>
            <Link to={`/documents?type=${doc.type}`} className="doc-props__link">
              {TYPE_LABEL[doc.type]}
            </Link>
          </dd>
        </div>
        <div>
          <dt>Важность</dt>
          <dd>
            <ImportanceMark value={doc.importance} />
          </dd>
        </div>
        <div>
          <dt>Актуальность</dt>
          <dd>
            <button
              type="button"
              className="link-button doc-props__actuality"
              onClick={onShowActuality}
              aria-label={`Актуальность: ${ACTUALITY_LABEL[actuality.status]}. Изменить или посмотреть историю`}
            >
              <ActualityMark actuality={actuality} />
            </button>
          </dd>
        </div>
        <div>
          <dt>Проверен</dt>
          <dd>
            {doc.reviewed_at ? formatDate(doc.reviewed_at) : REVIEW_LABEL[doc.review_state]}
            {doc.reviewed_at && doc.review_state === "stale" ? (
              <span className="review-flag">{REVIEW_LABEL[doc.review_state]}</span>
            ) : null}
          </dd>
        </div>
        <div>
          <dt>Источник</dt>
          <dd>
            {SOURCE_LABEL[doc.source]}
            {doc.web_url ? (
              <>
                {" "}
                <SourceLocation doc={doc} />
              </>
            ) : null}
          </dd>
        </div>
        <div>
          <dt>Ревизия</dt>
          <dd>
            <code className="doc-id doc-props__revision" title={doc.revision}>
              {shortRevision(doc.revision)}
            </code>
            {doc.index_state === "stale" ? <StaleMark /> : null}
          </dd>
        </div>
        <div>
          <dt>Связи</dt>
          <dd>
            {links.error ? (
              <span className="muted">не загрузились</span>
            ) : count === null ? (
              <span className="muted">загрузка…</span>
            ) : (
              <button type="button" className="link-button" onClick={onShowLinks}>
                {count === 0 ? "нет связей" : `${count} ${pluralRu(count, "документ", "документа", "документов")}`}
              </button>
            )}
            {unresolved > 0 ? <span className="flag doc-props__flag">нерешённых: {unresolved}</span> : null}
          </dd>
        </div>
      </dl>
      <button type="button" className={buttonClass("quiet", "sm", "doc-props__more")} onClick={onShowDetails}>
        Все сведения
      </button>
    </div>
  );
}

function ProposalRow({ proposal: p }: { proposal: ProposalSummary }) {
  return (
    <li className="doc-history__item">
      <Link to={`/proposals/${encodeURIComponent(p.id)}`}>{p.reason}</Link>
      <span className="doc-history__meta">
        <ProposalStateLabel status={p.status} />
        <span>{OPERATION_LABEL[p.operation]}</span>
        <span>{p.author}</span>
        <When value={p.created_at} />
      </span>
    </li>
  );
}

/** «История»: what the API really knows — the current revision, the proposals for this document, publication. */
function DocumentHistory({
  doc,
  proposals,
  publication,
  decisions,
  actualityVersion,
}: {
  doc: DocumentDetail;
  proposals: ProposalSummary[];
  publication: { data: DocumentPublicationStatus | null; failed: boolean };
  decisions: boolean;
  /** The assessment's version on the page: a save in the dialog reloads «История актуальности». */
  actualityVersion: number;
}) {
  const publisherOff = publication.data?.publisher.mode === "disabled";
  return (
    <div className="doc-history" id="doc-history">
      <section className="doc-history__block" aria-labelledby="history-revision-title">
        <h2 id="history-revision-title">Текущая ревизия</h2>
        <dl className="doc-history__facts">
          <div>
            <dt>Ревизия</dt>
            <dd>
              <code className="doc-id">{doc.revision}</code>
            </dd>
          </div>
          <div>
            <dt>Дата ревизии</dt>
            <dd>{doc.updated_at ? <time dateTime={doc.updated_at}>{formatDateTime(doc.updated_at)}</time> : "не указана"}</dd>
          </div>
          <div>
            <dt>Версия</dt>
            <dd>{doc.version ?? "не указана"}</dd>
          </div>
          <div>
            <dt>Проверен</dt>
            <dd>
              {formatDate(doc.reviewed_at)} · {REVIEW_LABEL[doc.review_state]}
            </dd>
          </div>
        </dl>
        <p className="muted">
          {doc.source === "local"
            ? "Приложение показывает только текущую ревизию: локальный workspace не хранит прежние ревизии."
            : `Приложение показывает только текущую ревизию. Прежние ревизии и их авторы — в истории источника (${SOURCE_LABEL[doc.source]}).`}
          {doc.web_url ? (
            <>
              {" "}
              <SourceLocation doc={doc} />
            </>
          ) : null}
        </p>
      </section>

      <section className="doc-history__block" aria-labelledby="history-actuality-block">
        <h2 id="history-actuality-block" className="visually-hidden">
          Актуальность
        </h2>
        <ActualityHistorySection documentId={doc.id} revision={doc.revision} version={actualityVersion} />
      </section>

      {decisions ? <DecisionHistorySection documentId={doc.id} revision={doc.revision} /> : null}

      <section className="doc-history__block" aria-labelledby="history-proposals-title">
        <h2 id="history-proposals-title">Предложения изменений</h2>
        {proposals.length === 0 ? (
          <p className="muted">К этому документу предложений изменений не было.</p>
        ) : (
          <ul className="doc-history__list">
            {proposals.map((p) => (
              <ProposalRow key={p.id} proposal={p} />
            ))}
          </ul>
        )}
      </section>

      {publication.data && !publisherOff ? (
        <PublicationSection status={publication.data} />
      ) : (
        <section className="doc-history__block" aria-labelledby="history-publication-title">
          <h2 id="history-publication-title">Публикация</h2>
          <p className="muted">
            {publication.failed
              ? "Состояние публикации недоступно."
              : publisherOff
                ? "Публикация в Confluence не настроена в этой установке."
                : "Загружаем состояние публикации…"}
          </p>
        </section>
      )}
    </div>
  );
}

/**
 * «Документы / Интеграции / ARIS / …»: the path of the documents tree («Документы» v2). The section and the group
 * open «Список» on that branch (the group with this document chosen); without the tree, the section by its type.
 */
export function treeCrumbs(doc: DocumentDetail, index: TreeIndex | null): Crumb[] {
  const place = index ? placeOf(index, doc.id) : { section: null, group: null };
  const nodeHref = (key: string, withDoc: boolean) =>
    `/documents?view=list&node=${encodeURIComponent(key)}${withDoc ? `&doc=${encodeURIComponent(doc.id)}` : ""}`;
  const section = place.section ?? { key: doc.type, label: TYPE_LABEL[doc.type] ?? doc.type };
  return [
    { label: "Документы", to: "/documents" },
    { label: section.label, to: nodeHref(section.key, !place.group) },
    ...(place.group ? [{ label: place.group.label, to: nodeHref(place.group.key, true) }] : []),
    { label: doc.title },
  ];
}

function DocumentBody({
  doc,
  proposals,
  links,
  reloadLinks,
  reloadDocument,
  publication,
}: {
  doc: DocumentDetail;
  proposals: ProposalList;
  links: LinksState;
  reloadLinks: () => void;
  /** Load the document again (after a version conflict of «Изменить важность»). */
  reloadDocument: () => void;
  publication: { data: DocumentPublicationStatus | null; failed: boolean };
}) {
  const location = useLocation();
  const navigate = useNavigate();
  const session = useSession();
  const aiMode = session?.features.ai_mode;
  // M6: the document's tasks (back-links of task ↔ document links) when the work module is on.

  const workOn = Boolean(session?.features.work_management) && session?.features.work_management !== "disabled";
  const aiOff = aiMode === "disabled";
  // The assistant panel, its ⌘J and the selection bar exist only when the assistant can be asked.
  const aiOn = canAsk(aiMode);
  const panelMode = useSidePanelMode();
  const [chosenView, setView] = useState<DocumentView>(() => viewForHash(location.hash));
  const qualityOn = Boolean(session?.features.quality_review);
  // «Проверка качества» exists only behind its feature: a link to it on another stand opens «Текст»
  const view: DocumentView = chosenView === "quality" && !qualityOn ? "text" : chosenView;
  // Closed by default; a docked panel the reader left open opens again (a sheet never opens by itself).
  const [panel, setPanel] = useState<DocumentPanel | null>(() => (panelMode === "inline" ? rememberedPanel(aiOn) : null));
  // A panel reopened on load is not the reader's action: it does not take the focus from the page.
  const [restored, setRestored] = useState(panel !== null);
  const [seenSearch, setSeenSearch] = useState(location.search);
  if (location.search !== seenSearch) {
    // A link to a quote of this same document («Открыть цитату» from «Проверка качества») stays on the page: the
    // quote is found and marked only in «Текст», so that segment opens.
    setSeenSearch(location.search);
    if (readQuoteTarget(location.search)) setView("text");
  }
  const [seenHash, setSeenHash] = useState(location.hash);
  if (location.hash !== seenHash) {
    // A link to an anchor (a citation, «Подробнее о публикации») opens the segment that holds it; a sheet over
    // the text steps aside so the cited place is visible.
    setSeenHash(location.hash);
    if (location.hash) {
      setView(viewForHash(location.hash));
      if (panelMode !== "inline") setPanel(null);
    }
  }
  const assistant = useDocumentAssistant(doc, aiMode);
  // The path follows the documents tree (a recent answer is reused); until it arrives, the section alone.
  const tree = useDocumentTree({ maxAgeMs: 60_000 });
  const tabRefs = useRef<Partial<Record<DocumentView, HTMLButtonElement | null>>>({});
  const toggleRef = useRef<HTMLButtonElement>(null);
  const frameRef = useRef<HTMLDivElement>(null);
  const markRange = useRef<Range | null>(null);
  const selected = assistant.composer.draft.selection;

  /** One right panel at a time; which one is open (or none) is remembered. */
  const changePanel = useCallback((next: DocumentPanel | null) => {
    setPanel(next);
    setRestored(false);
    writePreference(ASSISTANT_OPEN_KEY, next === "assistant" ? "1" : null);
    writePreference(DETAILS_OPEN_KEY, next === "details" ? "1" : null);
  }, []);
  const closePanel = useCallback(() => changePanel(null), [changePanel]);

  function takeSelection(selection: CapturedSelection) {
    assistant.takeSelection(selection);
    markRange.current = selection.range;
  }

  function clearSelection() {
    assistant.composer.setSelection(null);
    markRange.current = null;
  }

  /** Opens the assistant; a fragment the reader has selected in the text becomes its context. */
  function openAssistant() {
    const selection = captureSelection(frameRef.current?.querySelector(".prose") ?? null);
    if (selection) takeSelection(selection);
    changePanel("assistant");
  }

  function toggleAssistant() {
    if (panel === "assistant") changePanel(null);
    else openAssistant();
  }

  // ⌘J / Ctrl+J toggles the assistant — not while typing in another field (the panel's own field is fine).
  const toggleLatest = useRef(toggleAssistant);
  toggleLatest.current = toggleAssistant;
  useEffect(() => {
    if (!aiOn) return undefined;
    const onKeyDown = (event: KeyboardEvent) => {
      if (!isAssistantShortcut(event) || event.repeat) return;
      const target = event.target;
      if (isEditable(target) && !(target instanceof Element && target.closest(`#${ASSISTANT_PANEL_ID}`))) return;
      event.preventDefault();
      toggleLatest.current();
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [aiOn]);

  // The fragment stays marked in the text while it is the context of the open assistant.
  useEffect(() => {
    if (panel === "assistant" && selected && markRange.current) markSelection(markRange.current);
    else clearSelectionMark();
  }, [panel, selected]);
  useEffect(() => () => clearSelectionMark(), []);

  const improve = assistant.skill("improve_section");
  const selectionActions: SelectionAction[] = SELECTION_SKILLS.map(({ id, label }) =>
    id === "improve_section" && !assistant.canImprove
      ? {
          id,
          label,
          kind: "link",
          to: manualProposalHref(doc.id),
          description: `${improve?.unavailable_reason ?? "ИИ-правка сейчас недоступна."} Откроется ручное предложение изменения.`,
        }
      : { id, label, kind: "run" },
  );

  function onSelectionAction(skillId: string, selection: CapturedSelection) {
    takeSelection(selection);
    changePanel("assistant");
    assistant.runSkill(skillId, SELECTION_SKILLS.find((item) => item.id === skillId)?.label ?? skillId);
  }

  useEffect(() => {
    if (!location.hash) return undefined;
    const target = document.getElementById(decodeURIComponent(location.hash.slice(1)));
    if (!target) return undefined;
    target.scrollIntoView({ block: "start" });
    target.classList.add("is-targeted");
    return () => target.classList.remove("is-targeted");
  }, [location.hash, view]);

  // DEF-23: a link to a quote (entity evidence, a relation candidate) opens the text at that exact passage and marks
  // it; if this revision no longer holds the quote, its section is opened and the reader is told.
  const quoteTarget = useMemo(() => readQuoteTarget(location.search), [location.search]);
  const [quoteMissing, setQuoteMissing] = useState<{ section: string | null } | null>(null);
  useEffect(() => {
    setQuoteMissing(null);
    if (!quoteTarget || view !== "text") return undefined;
    const root = frameRef.current?.querySelector(".prose");
    if (!root) return undefined;
    const heading = quoteTarget.section ? plainText(quoteTarget.section) : null;
    const anchor = heading ? doc.sections.find((s) => plainText(s.heading) === heading)?.anchor : undefined;
    const sectionElement = anchor ? document.getElementById(anchor) : null;
    const occurrence = occurrenceAt(doc.content_markdown, quoteTarget.quote, quoteTarget.at);
    const range = findQuote(root, quoteTarget.quote, occurrence, sectionElement && root.contains(sectionElement) ? sectionElement : null);
    const block = range ? blockOf(range.startContainer, root) : sectionElement;
    if (!range) setQuoteMissing({ section: sectionElement ? quoteTarget.section : null });
    if (range) markQuote(range);
    if (!block) return range ? clearQuoteMark : undefined;
    block.scrollIntoView({ block: range ? "center" : "start" });
    block.classList.add("is-targeted");
    return () => {
      block.classList.remove("is-targeted");
      clearQuoteMark();
    };
  }, [quoteTarget, view, doc.content_html, doc.content_markdown, doc.sections]);

  function showView(next: DocumentView, focusTab = false) {
    setView(next);
    if (focusTab) requestAnimationFrame(() => tabRefs.current[next]?.focus());
  }

  const openProposals = proposals.items.filter((p) => p.status !== "rejected" && p.status !== "merged");
  // «Применить шаблон»: a preview, then a CHANGE PROPOSAL — the document itself never changes here.
  const [applyOpen, setApplyOpen] = useState(false);
  // «Изменить важность»: the same — a change proposal of the `importance` line, reviewed and merged in GitLab.
  const [importanceOpen, setImportanceOpen] = useState(false);
  // «Подтвердить проверку» (M12-G1): a change proposal of the `reviewed_at` line — never a direct write.
  const [freshnessOpen, setFreshnessOpen] = useState(false);
  // «Актуальность»: changed in place — the saved assessment is shown at once (the document and its revision stay).
  const [actualityOpen, setActualityOpen] = useState(false);
  const [actuality, setActuality] = useState<DocumentActuality>(doc.actuality ?? UNREVIEWED);
  const [seenActuality, setSeenActuality] = useState(doc.actuality);
  if (doc.actuality !== seenActuality) {
    setSeenActuality(doc.actuality);
    setActuality(doc.actuality ?? UNREVIEWED);
  }
  const confirmable = canConfirmFreshness(doc);
  const more: MenuItem[] = [
    {
      id: "details",
      label: panel === "details" ? "Скрыть сведения" : "Сведения о документе",
      icon: "info",
      onSelect: () => changePanel(panel === "details" ? null : "details"),
    },
    {
      id: "graph",
      label: "Показать на карте знаний",
      icon: "map",
      onSelect: () => navigate(`/graph?focus=${encodeURIComponent(doc.id)}`),
    },
    {
      id: "actuality",
      label: "Актуальность",
      icon: "check",
      description: `Сейчас: ${ACTUALITY_LABEL[actuality.status]}`,
      onSelect: () => setActualityOpen(true),
    },
    {
      id: "importance",
      label: "Изменить важность",
      icon: "edit",
      description: `Сейчас: ${importanceLabel(doc.importance)}`,
      onSelect: () => setImportanceOpen(true),
    },
    ...(confirmable
      ? [
          {
            id: "freshness",
            label: CONFIRM_FRESHNESS_LABEL,
            icon: "check" as const,
            description: doc.reviewed_at ? `Проверен: ${formatDate(doc.reviewed_at)}` : "Дата проверки не указана",
            onSelect: () => setFreshnessOpen(true),
          },
        ]
      : []),
    {
      id: "apply-template",
      label: "Применить шаблон",
      icon: "templates",
      description: doc.template_id ? `Сейчас: ${doc.template_id} v${doc.template_version ?? 1}` : "Документ без шаблона",
      onSelect: () => setApplyOpen(true),
    },
    ...(aiOff
      ? []
      : [
          {
            id: "ask",
            label: "Спросить ассистента",
            icon: "assistant" as const,
            onSelect: () => navigate(`/ask?about=${encodeURIComponent(doc.title)}`),
          },
        ]),
    { id: "raw", label: "Исходный Markdown", icon: "file-text", onSelect: () => showView("raw", true) },
  ];

  return (
    <article className={`document doc-page${panel && panelMode === "inline" ? " doc-page--with-panel" : ""}`}>
      <PageToolbar
        crumbs={treeCrumbs(doc, tree.index)}
        actions={
          <>
            <Link
              to={`/proposals/new?document=${encodeURIComponent(doc.id)}`}
              className={buttonClass("secondary", "md", "button--collapsible")}
            >
              <Icon name="edit" />
              <span className="button__label">Предложить изменение</span>
            </Link>
            {aiOn ? (
              <button
                ref={toggleRef}
                type="button"
                className={buttonClass("secondary", "md", "button--collapsible button--with-icon")}
                aria-pressed={panel === "assistant"}
                aria-controls={panel === "assistant" ? ASSISTANT_PANEL_ID : undefined}
                aria-keyshortcuts="Meta+J Control+J"
                title="Ассистент по документу (⌘J / Ctrl+J)"
                onClick={toggleAssistant}
              >
                <Icon name="assistant" />
                <span className="button__label">Ассистент</span>
              </button>
            ) : null}
            <Menu
              label="Действия с документом"
              align="end"
              groups={[{ items: more }]}
              trigger={(props) => <IconButton {...props} icon="more" label="Ещё" variant="secondary" />}
            />
          </>
        }
      />

      <div className="doc-page__body">
        <div className="doc-page__main">
          <header className="doc-head">
            <p className="doc-head__status">
              <StatusMark status={doc.status} />
              <code className="doc-id">{doc.id}</code>
              {doc.is_demo ? (
                <span className="doc-head__demo" title="Синтетический документ для проверки приложения — не источник фактов о банке.">
                  Демо-документ
                </span>
              ) : null}
            </p>
            <h1 className="doc-head__title">{doc.title}</h1>
            <DocumentProperties
              doc={doc}
              actuality={actuality}
              links={links}
              onShowLinks={() => showView("links", true)}
              onShowDetails={() => changePanel("details")}
              onShowActuality={() => setActualityOpen(true)}
            />
          </header>

          <ActualityNotice actuality={actuality} onOpen={() => setActualityOpen(true)} />

          {doc.index_state === "stale" ? (
            <Notice tone="warning">
              <strong>Версия может быть устаревшей.</strong> Последняя синхронизация не смогла обновить этот документ —
              показана последняя известная ревизия <code>{doc.revision}</code>
              {doc.updated_at ? ` от ${formatDateTime(doc.updated_at)}` : ""}. Актуальный текст в источнике может
              отличаться.
            </Notice>
          ) : null}
          {doc.status === "draft" || doc.status === "in_review" ? (
            <Notice tone="info">
              Документ не утверждён: ассистент использует его только если явно включить «Учитывать черновики».
            </Notice>
          ) : null}
          {doc.status === "deprecated" ? (
            <Notice tone="danger">Документ устарел и не используется ассистентом как доказательство.</Notice>
          ) : null}
          {doc.warnings.length > 0 ? (
            <Notice tone="warning">
              <p>Замечания проверки метаданных:</p>
              <ul>
                {doc.warnings.map((w) => (
                  <li key={`${w.code}-${w.field ?? ""}`}>{w.message}</li>
                ))}
              </ul>
            </Notice>
          ) : null}
          {openProposals.length > 0 ? (
            <Notice tone="info">
              <p>Предложения изменений к этому документу:</p>
              <ul>
                {openProposals.map((p) => (
                  <li key={p.id}>
                    <Link to={`/proposals/${p.id}`}>{p.reason}</Link> <ProposalStateLabel status={p.status} />
                  </li>
                ))}
              </ul>
            </Notice>
          ) : null}

          <div className="tabs doc-tabs" role="tablist" aria-label="Представление документа" onKeyDown={onTabListKeyDown}>
            {VIEWS.filter((option) => option.value !== "quality" || qualityOn).map((option) => (
              <button
                key={option.value}
                type="button"
                role="tab"
                id={`doc-tab-${option.value}`}
                ref={(el) => {
                  tabRefs.current[option.value] = el;
                }}
                aria-selected={view === option.value}
                tabIndex={view === option.value ? 0 : -1}
                aria-controls="doc-panel"
                onClick={() => setView(option.value)}
              >
                {option.label}
              </button>
            ))}
          </div>
          <div id="doc-panel" role="tabpanel" aria-labelledby={`doc-tab-${view}`} className={`doc-panel doc-panel--${view}`}>
            {view === "text" ? (
              // The text and its selection bar; focus lands here when the bar closes with Esc. The AI actions on
              // the whole document are in the assistant panel (⌘J), never under the text.
              <div className="doc-text" ref={frameRef} tabIndex={-1}>
                {quoteTarget && quoteMissing ? (
                  <Notice tone="info">
                    <p>
                      Цитата не найдена в этой ревизии документа — возможно, текст изменился после того, как на него сослались.
                      {quoteMissing.section ? ` Открыт раздел «${quoteMissing.section}».` : ""}
                    </p>
                  </Notice>
                ) : null}
                <WikiLinkPreviewArea>
                  <SafeHtml html={doc.content_html} className="prose" />
                </WikiLinkPreviewArea>
                {aiOn ? <SelectionToolbar frameRef={frameRef} actions={selectionActions} onAction={onSelectionAction} /> : null}
              </div>
            ) : view === "links" ? (
              <DocumentLinksPanel
                links={links.data}
                error={links.error}
                loading={links.loading}
                onRetry={reloadLinks}
                actions={
                  <Link to={`/graph?focus=${encodeURIComponent(doc.id)}`} className={buttonClass("secondary", "sm")}>
                    <Icon name="map" size={14} />
                    Связи на графе
                  </Link>
                }
                extra={workOn ? <DocumentTasksPanel documentId={doc.id} /> : null}
              />
            ) : view === "history" ? (
              <DocumentHistory
                doc={doc}
                proposals={proposals.items}
                publication={publication}
                decisions={Boolean(session?.features.decision_history)}
                actualityVersion={actuality.version}
              />
            ) : view === "quality" ? (
              <QualityReviewSection target={{ kind: "document", id: doc.id, revision: doc.revision }} />
            ) : (
              <pre className="raw-source" id="doc-raw">
                <code>{doc.raw}</code>
              </pre>
            )}
          </div>
        </div>

        {panel === "details" ? (
          <SidePanel
            id="document-details"
            title="Сведения о документе"
            mode={panelMode}
            onClose={closePanel}
            focusOnOpen={!restored}
          >
            <DocumentDetails
              doc={doc}
              publication={{ status: publication.data, failed: publication.failed }}
              onChangeImportance={() => setImportanceOpen(true)}
              onConfirmFreshness={confirmable ? () => setFreshnessOpen(true) : undefined}
            />
          </SidePanel>
        ) : panel === "assistant" && aiOn && aiMode ? (
          <DocumentAssistantPanel
            doc={doc}
            assistant={assistant}
            mode={panelMode}
            aiMode={aiMode}
            onClose={closePanel}
            onClearSelection={clearSelection}
            toggleRef={toggleRef}
            focusOnOpen={!restored}
          />
        ) : null}
      </div>
      {actualityOpen ? (
        <ActualityDialog
          doc={doc}
          onClose={() => setActualityOpen(false)}
          onSaved={setActuality}
          onReload={() => {
            setActualityOpen(false);
            reloadDocument();
          }}
        />
      ) : null}
      {importanceOpen ? (
        <ImportanceDialog
          doc={doc}
          onClose={() => setImportanceOpen(false)}
          onCreated={(proposal) => navigate(`/proposals/${encodeURIComponent(proposal.id)}`)}
          onReload={reloadDocument}
        />
      ) : null}
      {freshnessOpen ? (
        <FreshnessConfirmDialog
          doc={doc}
          onClose={() => setFreshnessOpen(false)}
          onCreated={(proposal) => navigate(`/proposals/${encodeURIComponent(proposal.id)}`)}
          onReload={reloadDocument}
        />
      ) : null}
      {applyOpen ? (
        <ApplyTemplatePanel
          target={{ kind: "document", id: doc.id }}
          currentTemplateId={doc.template_id ?? null}
          onClose={() => setApplyOpen(false)}
          onApplied={(proposal) => navigate(`/proposals/${encodeURIComponent(proposal.id)}`)}
        />
      ) : null}
    </article>
  );
}

export function DocumentPage() {
  const { id = "" } = useParams();
  const { data, error, loading, reload } = useAsync(() => loadDocument(id), id);
  // Loaded separately: a publication or links problem never hides the document itself.
  const publication = useAsync(() => api.documentPublication(id), `publication-${id}`);
  const links = useAsync(() => api.documentLinks(id), `links-${id}`);

  if (loading && !data) return <Loading label="Загрузка документа…" />;
  if (error) {
    return (
      <div className="stack">
        <ErrorState
          error={error}
          onRetry={error.status >= 500 || error.status === 0 ? reload : undefined}
          title={error.status === 404 ? "Документ не найден" : undefined}
          page
        />
        <Link to="/documents" className="text-link">
          Вернуться к списку документов
        </Link>
      </div>
    );
  }
  if (!data) return null;
  return (
    <DocumentBody
      key={data.doc.id}
      doc={data.doc}
      proposals={data.proposals}
      links={{ data: links.data, error: links.error, loading: links.loading }}
      reloadLinks={links.reload}
      reloadDocument={reload}
      publication={{ data: publication.data, failed: publication.error !== null }}
    />
  );
}
