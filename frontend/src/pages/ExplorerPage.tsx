import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api } from "../api/client";
import { DocsBrowser } from "../components/docs/DocsBrowser";
import { DocsOverview } from "../components/docs/DocsOverview";
import { DocsTable } from "../components/docs/DocsTable";
import { EmptyState } from "../components/Feedback";
import { IndexStatusNotice } from "../components/IndexStatusNotice";
import { PageToolbar } from "../components/shell/PageToolbar";
import { buttonClass, IconButton } from "../components/ui/Button";
import { Icon } from "../components/ui/Icon";
import { graphHref } from "../lib/catalog";
import {
  DOC_PARAM,
  DOCS_VIEWS,
  NODE_PARAM,
  queryOf,
  rememberDocsView,
  resolveView,
  searchChanges,
  SINGLE_SCREEN,
  singleShowsList,
  VIEW_LABEL,
  VIEW_PARAM,
  withParams,
  type DocsView,
} from "../lib/docsView";
import { useAsync } from "../lib/useAsync";
import { useDocumentTree } from "../lib/useDocumentTree";
import { useMediaQuery } from "../lib/useMediaQuery";

/** The view switch and the search field leave the toolbar below this width. */
const COMPACT_TOOLBAR = "(max-width: 1279.98px)";
/** Typing in the search field updates the results after this pause (Enter at once). */
const SEARCH_DELAY_MS = 300;

/**
 * `/documents` — «Документы» v2 (docs/ui-v2/documents/specs/DOCUMENTS_V2.md): the toolbar with Обзор | Список |
 * Таблица | Карта, the search field and «Создать документ», then the chosen view. The view, the tree node, the
 * previewed document, the search and the table's filters live in the URL (lib/docsView.ts), so a link can be
 * shared and «Назад» walks back; the chosen view is also remembered in this browser. «Список» is the default.
 */
export function ExplorerPage() {
  const [params, setParams] = useSearchParams();
  const view = resolveView(params);
  const query = queryOf(params);
  const [draftQuery, setDraftQuery] = useState(query);
  const compact = useMediaQuery(COMPACT_TOOLBAR);
  const single = useMediaQuery(SINGLE_SCREEN);
  const tree = useDocumentTree();
  const index = useAsync(() => api.indexStatus(), "index-status");
  const typing = useRef<number | undefined>(undefined);

  // The URL changed (Назад, a chip, a link): the field follows — unless it only differs by spaces still being typed.
  useEffect(() => setDraftQuery((draft) => (draft.trim() === query ? draft : query)), [query]);
  useEffect(() => () => window.clearTimeout(typing.current), []);
  // The URL always names the view on screen (replacing the entry): a shared link opens the same view for a
  // colleague whatever they chose before, and «Назад» returns to what was shown, not to the remembered choice.
  useEffect(() => {
    if (params.get(VIEW_PARAM) !== view) setParams(withParams(params, { [VIEW_PARAM]: view }), { replace: true });
  }, [params, view, setParams]);

  function chooseView(next: DocsView) {
    rememberDocsView(next);
    if (next === view) return;
    // Pages of the list and of the table do not line up.
    setParams(withParams(params, { [VIEW_PARAM]: next, page: null }));
  }

  function search(text: string, replace: boolean) {
    window.clearTimeout(typing.current);
    if (text.trim() === query) return;
    setParams(withParams(params, searchChanges(text)), { replace });
  }

  function onType(text: string) {
    setDraftQuery(text);
    window.clearTimeout(typing.current);
    typing.current = window.setTimeout(() => search(text, true), SEARCH_DELAY_MS);
  }

  function onSearch(event: FormEvent) {
    event.preventDefault();
    search(draftQuery, false);
  }

  const notice = index.data ? <IndexStatusNotice status={index.data} /> : null;
  // An empty base (a new instance): the first step is to bring documents in — a ZIP, a folder or files at once.
  const empty = tree.data?.total === 0 && !query;

  // A phone shows «Список» one screen at a time: «Назад» in the toolbar returns from a branch (or a search) to the tree.
  const back =
    view === "list" && single && singleShowsList(params) ? (
      <IconButton
        icon="chevron"
        label="Назад"
        title="Назад к разделам"
        size="sm"
        className="docs-back"
        onClick={() => setParams(withParams(params, { [NODE_PARAM]: null, [DOC_PARAM]: null, ...searchChanges("") }))}
      />
    ) : null;

  const viewSwitch = (
    <div className="view-switch" role="group" aria-label="Вид раздела">
      {DOCS_VIEWS.map((option) => (
        <button
          key={option}
          type="button"
          className="view-switch__item"
          aria-pressed={view === option}
          onClick={() => chooseView(option)}
        >
          {VIEW_LABEL[option]}
        </button>
      ))}
      <Link to={graphHref(params)} className="view-switch__item">
        Карта
      </Link>
    </div>
  );

  // The overview has nothing to search (design docs-03); the list and the table search the whole base.
  const searchForm =
    view === "overview" ? null : (
      <form className="catalog-search" role="search" onSubmit={onSearch}>
        <label htmlFor="docs-search" className="visually-hidden">
          Найти в документах
        </label>
        <Icon name="search" className="catalog-search__icon" />
        <input
          id="docs-search"
          type="search"
          value={draftQuery}
          onChange={(e) => onType(e.target.value)}
          placeholder="Название, ID, тег или система"
          title="Название, текст, теги, системы, связанные ID"
          maxLength={200}
          autoComplete="off"
        />
      </form>
    );

  return (
    <div className={`catalog docs docs--${view}`}>
      <PageToolbar
        title="Документы"
        lead={back}
        meta={compact ? null : viewSwitch}
        actions={
          <>
            {compact ? null : searchForm}
            {/* On a narrow toolbar the two actions shrink to their icons, «Импорт» first (app.css «docs-toolbar»); the
                tooltip and the hidden label keep their names. */}
            <Link
              to="/documents/onboarding"
              title="Импортировать документы"
              className={buttonClass("secondary", "md", "button--collapsible button--with-icon docs-toolbar__import")}
            >
              <Icon name="upload" />
              <span className="button__label">Импортировать документы</span>
            </Link>
            <Link
              to="/documents/new"
              title="Создать документ"
              className={buttonClass("primary", "md", "button--collapsible button--with-icon docs-toolbar__create")}
            >
              <Icon name="plus" />
              <span className="button__label">Создать документ</span>
            </Link>
          </>
        }
      />
      {/* The toolbar names the page; the heading keeps the page outline for assistive technology. */}
      <h1 className="visually-hidden">Документы</h1>

      {compact ? (
        <div className="catalog__top">
          {viewSwitch}
          {searchForm}
        </div>
      ) : null}

      {empty ? (
        <EmptyState title="В базе пока нет документов">
          <p className="muted">
            Загрузите существующие документы пакетом — ZIP-архивом, папкой или файлами: импорт разберёт их, предложит метаданные и связи и
            создаст черновики после вашей проверки.
          </p>
          <Link to="/documents/onboarding" className={buttonClass("primary", "md")}>
            Импортировать документы
          </Link>
        </EmptyState>
      ) : null}

      {view === "overview" ? (
        <DocsOverview tree={tree} notice={notice} />
      ) : view === "list" ? (
        <DocsBrowser tree={tree} notice={notice} />
      ) : (
        <DocsTable tree={tree} notice={notice} />
      )}
    </div>
  );
}
