import type { IconName } from "../components/ui/Icon";

/*
 * The shell's map of the routes in App.tsx (docs/ui-v2/specs/03_SCREENS.md §1): sidebar items, which item a
 * route belongs to, the default path shown in the page toolbar, the browser tab title and the content width.
 * Routes themselves do not change here.
 */

export type NavId =
  | "assistant"
  | "review"
  | "documents"
  | "map"
  | "templates"
  | "projects"
  | "proposals"
  | "publications"
  | "integrations";

export interface NavItem {
  id: NavId;
  label: string;
  icon: IconName;
  to: string;
}

export interface NavGroup {
  id: string;
  /** No label for the first group (Ассистент, Ревью). */
  label: string | null;
  items: NavItem[];
}

/**
 * «Ревью»: proposals «Готово к ревью» that someone else created — nobody reviews their own change. The same
 * filters as the API (GET /api/drafts?status=ready_for_review&exclude_own=true); there is no reviewer assignment.
 */
export const REVIEW_HREF = "/proposals?status=ready_for_review&exclude_own=true";

/**
 * «Предложения»: the open proposals — the sidebar count and the list behind it show the same thing
 * (GET /api/drafts?open_only=true; open = draft, ready for review, being sent, in a GitLab MR, sending failed).
 */
export const PROPOSALS_HREF = "/proposals?open_only=true";

/** The location is the «Ревью» list (the proposals page with both review filters). */
export function isReviewList(pathname: string, search: string): boolean {
  const params = new URLSearchParams(search);
  return pathname === "/proposals" && params.get("status") === "ready_for_review" && params.get("exclude_own") === "true";
}

/**
 * The Confluence publisher's row on the integrations page (its state, target and the server's message): the
 * «Публикации» page links there when publication is off or its check failed.
 */
export const PUBLISHER_INTEGRATION_HREF = "/integrations#integration-confluence_publisher";

/**
 * @param work M6 «Проекты»: shown unless the server reports the work module switched off
 *   (`session.features.work_management === "disabled"`, TASK_SYSTEM=disabled).
 */
export function navGroups(askAvailable: boolean, work = true): NavGroup[] {
  return [
    {
      id: "main",
      label: null,
      items: [
        // Without an AI provider the start page is a search page, not an assistant.
        askAvailable
          ? { id: "assistant", label: "Ассистент", icon: "assistant", to: "/" }
          : { id: "assistant", label: "Главная", icon: "home", to: "/" },
        { id: "review", label: "Ревью", icon: "review", to: REVIEW_HREF },
      ],
    },
    {
      id: "knowledge",
      label: "Знания",
      items: [
        { id: "documents", label: "Документы", icon: "documents", to: "/documents" },
        { id: "map", label: "Карта знаний", icon: "map", to: "/graph" },
        { id: "templates", label: "Шаблоны", icon: "templates", to: "/templates" },
      ],
    },
    {
      id: "work",
      label: "Работа",
      items: [
        ...(work ? [{ id: "projects", label: "Проекты", icon: "projects", to: "/projects" } satisfies NavItem] : []),
        { id: "proposals", label: "Предложения", icon: "proposals", to: PROPOSALS_HREF },
        { id: "publications", label: "Публикации", icon: "publications", to: "/publications" },
      ],
    },
    {
      id: "system",
      label: "Система",
      items: [{ id: "integrations", label: "Интеграции", icon: "integrations", to: "/integrations" }],
    },
  ];
}

/** Which sidebar item the current location belongs to (null: a page outside the navigation, e.g. 404). */
export function activeNav(pathname: string, search: string): NavId | null {
  if (pathname === "/" || pathname === "/ask" || pathname.startsWith("/ask/")) return "assistant";
  if (isReviewList(pathname, search)) return "review";
  if (pathname.startsWith("/proposals")) return "proposals";
  if (pathname.startsWith("/documents")) return "documents";
  if (pathname.startsWith("/graph")) return "map";
  if (pathname.startsWith("/templates")) return "templates";
  if (pathname === "/projects" || pathname.startsWith("/projects/") || pathname.startsWith("/tasks/")) return "projects";
  if (pathname === "/publications" || pathname.startsWith("/publications/")) return "publications";
  if (pathname.startsWith("/integrations")) return "integrations";
  return null;
}

export interface Crumb {
  label: string;
  /** A link back up the path; the last crumb (the current page) has none. */
  to?: string;
}

const DOCS: Crumb = { label: "Документы", to: "/documents" };

/**
 * The path the page toolbar shows until (or unless) the page sets a more specific one with <PageToolbar>.
 * One crumb is a plain title.
 */
export function defaultCrumbs(pathname: string, askAvailable: boolean): Crumb[] {
  if (pathname === "/") return [{ label: askAvailable ? "Ассистент" : "Главная" }];
  if (pathname === "/ask") return [{ label: "Ассистент" }];
  if (pathname === "/documents") return [{ label: "Документы" }];
  if (pathname === "/documents/new") return [DOCS, { label: "Новый документ" }];
  if (pathname === "/documents/import") return [DOCS, { label: "Новый документ", to: "/documents/new" }, { label: "Импорт Markdown" }];
  if (pathname === "/documents/onboarding") return [DOCS, { label: "Массовый импорт" }];
  if (/^\/documents\/[^/]+\/edit$/.test(pathname)) return [DOCS, { label: "Редактирование документа" }];
  if (pathname.startsWith("/documents/")) return [DOCS, { label: "Документ" }];
  if (pathname === "/graph") return [{ label: "Карта знаний" }];
  if (pathname === "/graph/entities") return [{ label: "Карта знаний", to: "/graph" }, { label: "Предметные сущности" }];
  if (pathname === "/graph/discovery") return [{ label: "Карта знаний", to: "/graph" }, { label: "Связи на проверке" }];
  if (pathname === "/templates") return [{ label: "Шаблоны" }];
  if (pathname === "/templates/new") return [{ label: "Шаблоны", to: "/templates" }, { label: "Новый шаблон" }];
  if (/^\/templates\/[^/]+\/edit$/.test(pathname)) return [{ label: "Шаблоны", to: "/templates" }, { label: "Редактор шаблона" }];
  if (pathname.startsWith("/templates/")) return [{ label: "Шаблоны", to: "/templates" }, { label: "Шаблон" }];
  if (pathname === "/proposals") return [{ label: "Предложения" }];
  if (pathname === "/proposals/new") return [{ label: "Предложения", to: "/proposals" }, { label: "Новое предложение" }];
  if (pathname.startsWith("/proposals/")) return [{ label: "Предложения", to: "/proposals" }, { label: "Предложение" }];
  if (pathname === "/projects") return [{ label: "Проекты" }];
  if (pathname.startsWith("/projects/")) return [{ label: "Проекты", to: "/projects" }, { label: "Проект" }];
  if (pathname.startsWith("/tasks/")) return [{ label: "Проекты", to: "/projects" }, { label: "Задача" }];
  if (pathname === "/publications") return [{ label: "Публикации" }];
  if (pathname.startsWith("/publications/")) return [{ label: "Публикации", to: "/publications" }, { label: "Публикация" }];
  if (pathname === "/integrations") return [{ label: "Интеграции" }];
  if (pathname.startsWith("/corporate/")) return [{ label: "Корпоративная страница" }];
  return [{ label: "Страница не найдена" }];
}

/** The browser tab title: the page's own name, then the product. */
export function documentTitle(pathname: string, askAvailable: boolean): string {
  const crumbs = defaultCrumbs(pathname, askAvailable);
  return `${crumbs[crumbs.length - 1]?.label ?? "Semantic Knowledge Hub"} — база знаний семантического слоя`;
}

/** A document page (not «Новый документ» or the import): it centres its own text column and docks a right panel. */
function isDocumentPage(pathname: string): boolean {
  return (
    /^\/documents\/[^/]+$/.test(pathname) &&
    pathname !== "/documents/new" &&
    pathname !== "/documents/import" &&
    pathname !== "/documents/onboarding"
  );
}

/**
 * How wide the page content is: tables, the map and a document (its text column plus a right panel) use the
 * full width of the work area, the dialog a text column (≤ 780 px), everything else a centred column up to 80 rem.
 */
export function contentWidth(pathname: string): "wide" | "text" | "default" {
  if (
    pathname === "/graph" ||
    pathname === "/graph/entities" ||
    pathname === "/graph/discovery" ||
    pathname === "/documents" ||
    pathname === "/proposals" ||
    pathname === "/publications" ||
    pathname.startsWith("/projects/") ||
    isDocumentPage(pathname)
  ) {
    return "wide";
  }
  if (pathname === "/ask") return "text";
  return "default";
}
