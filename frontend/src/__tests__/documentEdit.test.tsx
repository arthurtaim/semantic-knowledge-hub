import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { DocumentEditStart, NewDocumentView } from "../api/types";
import { CHECK_DELAY_MS } from "../components/DocumentEditor";
import { DocumentEditPage } from "../pages/DocumentEditPage";
import { ProposalEditorPage } from "../pages/ProposalEditorPage";
import { arisDetail, checkResponse, proposal } from "./fixtures";
import { mockApi, renderRoutes, type MockRoute, type RecordedCall } from "./helpers";

/*
 * The unified editor for an EXISTING document (docs/UNIFIED_DOCUMENT_EDITOR.md): «Редактировать» opens the form of
 * «Новый документ» filled from the file; the draft is a change proposal built from the form (`fields` + `body`) — the
 * server rewrites only the changed keys, so the client never sends a YAML of an existing document.
 */

const DOC = "SEM-INT-ARIS-001";
const DRAFT = "a".repeat(32);
const REVISION = "sha256:df6c505c42a7e51e";
const BODY = "# ARIS integration\n\nОткрытые вопросы интеграции.\n";
const AFTER_CHECK = { timeout: CHECK_DELAY_MS + 1000 };

const META: Record<string, unknown> = {
  id: DOC,
  title: "ARIS integration — questions for discovery",
  type: "integration",
  status: "approved",
  owner: "team-semantic",
  tags: ["aris", "integration"],
  related_ids: ["SEM-ARCH-001"],
  source_refs: [],
  summary: "Вопросы к ARIS.",
  importance: "t2",
  template: "integration",
  template_version: 2,
  relations: { depends_on: ["SEM-ARCH-001"] },
};

function startView(overrides: Partial<DocumentEditStart> = {}): DocumentEditStart {
  return { document_id: DOC, revision: REVISION, path: "integrations/SEM-INT-ARIS-001.md", metadata: META, body: BODY, ...overrides };
}

function changeDraft(fields: NewDocumentView = { metadata: META, body: BODY }, overrides = {}) {
  return proposal({ id: DRAFT, document_fields: fields, document_path: "integrations/SEM-INT-ARIS-001.md", ...overrides });
}

const ROUTES = {
  "/documents/:id/edit": <DocumentEditPage />,
  "/documents/new": <p>Новый документ</p>,
  "/proposals/new": <ProposalEditorPage />,
};
const location = () => screen.getByTestId("location").textContent;
const calls = (recorded: RecordedCall[], method: string, url: string) =>
  recorded.filter((c) => c.method === method && c.url === url);

function editRoutes(extra: MockRoute[] = []): MockRoute[] {
  return [
    ...extra,
    { path: `/api/documents/${DOC}/edit-view`, body: startView() },
    { method: "POST", path: "/api/drafts/check-edit", body: checkResponse({ path: "integrations/SEM-INT-ARIS-001.md" }) },
  ];
}

afterEach(() => vi.restoreAllMocks());

describe("Unified editor: an existing document", () => {
  it("opens the form filled from the file; ID, section, status and path are shown, not edited", async () => {
    mockApi(editRoutes());
    renderRoutes(`/documents/${DOC}/edit`, ROUTES);

    expect(await screen.findByRole("heading", { name: "Редактирование документа" })).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: /^Название/ })).toHaveValue("ARIS integration — questions for discovery");
    const id = screen.getByRole("textbox", { name: /^ID документа/ });
    expect(id).toHaveValue(DOC);
    expect(id).toHaveAttribute("readonly");
    expect(screen.getByRole("textbox", { name: /^Владелец/ })).toHaveValue("team-semantic");
    expect(screen.getByRole("textbox", { name: /^Теги/ })).toHaveValue("aris, integration");
    expect(screen.getByRole("combobox", { name: "Уровень важности" })).toHaveValue("t2");
    expect(screen.getByRole("textbox", { name: /Путь в репозитории/ })).toHaveAttribute("readonly");
    expect(screen.getByRole("textbox", { name: /Markdown/ })).toHaveValue(BODY);
    expect(screen.getByRole("textbox", { name: /^Причина изменения/ })).toHaveValue("");
    // the template is shown, never re-applied: no «Применить шаблон» for an existing document
    expect(screen.queryByText("Шаблон", { selector: ".field__label" })).not.toBeInTheDocument();
    expect(screen.getByText(/шаблон «integration» v2/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Открыть исходный текст (YAML и Markdown)" })).toHaveAttribute(
      "href",
      `/proposals/new?document=${DOC}&raw=1`,
    );
  });

  it("the first save sends only what was changed (no YAML) and the URL then resumes the same draft", async () => {
    const recorded = mockApi(
      editRoutes([
        { method: "POST", path: "/api/drafts", body: changeDraft(undefined, { reason: "Уточнить название" }) },
        { method: "PUT", path: `/api/drafts/${DRAFT}`, body: changeDraft(undefined, { edit_version: 2 }) },
      ]),
    );
    renderRoutes(`/documents/${DOC}/edit`, ROUTES);
    const title = await screen.findByRole("textbox", { name: /^Название/ });
    await userEvent.clear(title);
    await userEvent.type(title, "ARIS: вопросы");
    await userEvent.type(screen.getByRole("textbox", { name: /^Причина изменения/ }), "Уточнить название");
    await userEvent.click(screen.getByRole("button", { name: "Сохранить черновик" }));

    await waitFor(() => expect(location()).toBe(`/documents/${DOC}/edit?draft=${DRAFT}`));
    const [create] = calls(recorded, "POST", "/api/drafts");
    expect(create?.body).toMatchObject({
      document_id: DOC,
      base_revision: REVISION,
      reason: "Уточнить название",
      origin: "manual",
      body: BODY,
    });
    // only the edited field: an untouched one is never rewritten, however the form shows it
    expect((create?.body as { fields: unknown }).fields).toEqual({ title: "ARIS: вопросы" });
    expect(create?.body).not.toHaveProperty("proposed_content");
    // the editor stays mounted: what the person typed is still there
    expect(screen.getByRole("textbox", { name: /^Название/ })).toHaveValue("ARIS: вопросы");
    // the live check is of the change (based on the revision), never of a new document
    await waitFor(() => expect(calls(recorded, "POST", "/api/drafts/check-edit").length).toBeGreaterThan(0), AFTER_CHECK);
    expect(calls(recorded, "POST", "/api/authoring/check")).toHaveLength(0);

    // the saved draft is the new starting point: putting the old title back sends it, nothing else
    await userEvent.clear(screen.getByRole("textbox", { name: /^Название/ }));
    await userEvent.type(screen.getByRole("textbox", { name: /^Название/ }), "ARIS integration — questions for discovery");
    await userEvent.click(screen.getByRole("button", { name: "Сохранить черновик" }));
    await waitFor(() => expect(calls(recorded, "PUT", `/api/drafts/${DRAFT}`)).toHaveLength(1));
    const [save] = calls(recorded, "PUT", `/api/drafts/${DRAFT}`);
    expect((save?.body as { fields: unknown }).fields).toEqual({ title: "ARIS integration — questions for discovery" });
  });

  it("a value the form shows only approximately is never sent when it was not touched", async () => {
    const odd = { ...META, source_refs: ["Confluence DEMO, раздел 3"], tags: ["a", "b", "a"], importance: "T2" };
    const recorded = mockApi([
      { path: `/api/documents/${DOC}/edit-view`, body: startView({ metadata: odd }) },
      { method: "POST", path: "/api/drafts/check-edit", body: checkResponse() },
      { method: "POST", path: "/api/drafts", body: changeDraft() },
    ]);
    renderRoutes(`/documents/${DOC}/edit`, ROUTES);
    await userEvent.type(await screen.findByRole("textbox", { name: /Markdown/ }), "Дополнение.");
    await userEvent.type(screen.getByRole("textbox", { name: /^Причина изменения/ }), "Только текст");
    await userEvent.click(screen.getByRole("button", { name: "Сохранить черновик" }));
    await waitFor(() => expect(calls(recorded, "POST", "/api/drafts")).toHaveLength(1));
    const [create] = calls(recorded, "POST", "/api/drafts");
    expect((create?.body as { fields: unknown }).fields).toEqual({});
    expect((create?.body as { body: string }).body).toContain("Дополнение.");
  });

  it("a hand-typed ID in another case opens the document's own address before anything is typed", async () => {
    mockApi([
      { path: "/api/documents/sem-int-aris-001/edit-view", body: startView() },
      { path: `/api/documents/${DOC}/edit-view`, body: startView() },
      { method: "POST", path: "/api/drafts/check-edit", body: checkResponse() },
    ]);
    renderRoutes("/documents/sem-int-aris-001/edit", ROUTES);
    await waitFor(() => expect(location()).toBe(`/documents/${DOC}/edit`));
    expect(await screen.findByRole("textbox", { name: /^Название/ })).toHaveValue("ARIS integration — questions for discovery");
  });

  it("resumes a stored change draft and saves it with the form and the version it was read at", async () => {
    const stored = changeDraft({ metadata: { ...META, title: "ARIS: черновик" }, body: BODY }, { edit_version: 3 });
    const recorded = mockApi(
      editRoutes([
        { path: `/api/drafts/${DRAFT}`, body: stored },
        { method: "PUT", path: `/api/drafts/${DRAFT}`, body: { ...stored, edit_version: 4 } },
      ]),
    );
    renderRoutes(`/documents/${DOC}/edit?draft=${DRAFT}`, ROUTES);
    const title = await screen.findByRole("textbox", { name: /^Название/ });
    expect(title).toHaveValue("ARIS: черновик");
    expect(screen.getByRole("textbox", { name: /^Причина изменения/ })).toHaveValue("Уточнение формулировки");
    await userEvent.type(screen.getByRole("textbox", { name: /^Описание/ }), " Дополнено.");
    await userEvent.click(screen.getByRole("button", { name: "Сохранить черновик" }));

    await waitFor(() => expect(calls(recorded, "PUT", `/api/drafts/${DRAFT}`)).toHaveLength(1));
    const [save] = calls(recorded, "PUT", `/api/drafts/${DRAFT}`);
    expect(save?.body).toMatchObject({ expected_version: 3, body: BODY });
    expect((save?.body as { fields: unknown }).fields).toEqual({ summary: "Вопросы к ARIS. Дополнено." });
    expect(save?.body).not.toHaveProperty("proposed_content");
    expect(calls(recorded, "GET", `/api/documents/${DOC}/edit-view`)).toHaveLength(0);
    expect(screen.getByRole("link", { name: "Открыть исходный текст (YAML и Markdown)" })).toHaveAttribute(
      "href",
      `/proposals/new?edit=${DRAFT}&raw=1`,
    );
  });

  it("a revision conflict before the first save reopens the current revision and keeps the typed text visible", async () => {
    const conflict = { code: "revision_conflict", message: "Документ изменился после начала редактирования.", request_id: "t" };
    const recorded = mockApi(editRoutes([{ method: "POST", path: "/api/drafts", status: 409, body: conflict }]));
    renderRoutes(`/documents/${DOC}/edit`, ROUTES);
    const body = await screen.findByRole("textbox", { name: /Markdown/ });
    await userEvent.type(body, "Моя правка.");
    await userEvent.type(screen.getByRole("textbox", { name: /^Теги/ }), ", clients");
    await userEvent.type(screen.getByRole("textbox", { name: /^Причина изменения/ }), "Дополнить");
    await userEvent.click(screen.getByRole("button", { name: "Сохранить черновик" }));

    expect(await screen.findByText(/Пока вы редактировали, документ изменился/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Открыть актуальную версию" }));
    const notice = await screen.findByText(/Редактор открыт с актуальной версией/);
    await waitFor(() => expect(calls(recorded, "GET", `/api/documents/${DOC}/edit-view`)).toHaveLength(2));
    const box = notice.closest(".notice") as HTMLElement;
    await userEvent.click(within(box).getByText("Показать прежний текст"));
    expect(within(box).getByText(/Моя правка\./)).toBeInTheDocument();
    // the fields typed before are shown too, not only the text
    expect(within(box).getByText("aris, integration, clients")).toBeInTheDocument();
    expect(within(box).getByText("Дополнить")).toBeInTheDocument();
    expect(location()).toBe(`/documents/${DOC}/edit`);
  });

  it("a revision conflict found by the live check offers the current version", async () => {
    const conflict = { code: "revision_conflict", message: "Документ изменился после начала редактирования.", request_id: "t" };
    const recorded = mockApi([
      { path: `/api/documents/${DOC}/edit-view`, body: startView() },
      { method: "POST", path: "/api/drafts/check-edit", status: 409, body: conflict },
    ]);
    renderRoutes(`/documents/${DOC}/edit`, ROUTES);
    await userEvent.type(await screen.findByRole("textbox", { name: /Markdown/ }), "Правка.");
    const check = screen.getByRole("region", { name: "Проверка" });
    await userEvent.click(await within(check).findByRole("button", { name: "Открыть актуальную версию" }, AFTER_CHECK));
    await waitFor(() => expect(calls(recorded, "GET", `/api/documents/${DOC}/edit-view`)).toHaveLength(2));
  });

  it("a file whose metadata the form cannot read offers the raw editor", async () => {
    const layout = { code: "frontmatter_invalid_yaml", message: "Некорректный YAML.", request_id: "t" };
    mockApi([{ path: `/api/documents/${DOC}/edit-view`, status: 422, body: layout }]);
    renderRoutes(`/documents/${DOC}/edit`, ROUTES);
    expect(await screen.findByText("YAML-блок документа некорректен")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Открыть исходный текст (YAML и Markdown)" })).toHaveAttribute(
      "href",
      `/proposals/new?document=${DOC}&raw=1`,
    );
  });
});

describe("Unified editor: stored drafts and the old links", () => {
  it("a draft of a NEW document opens in «Новый документ»; a closed draft says so", async () => {
    mockApi([{ path: `/api/drafts/${DRAFT}`, body: changeDraft(undefined, { operation: "create" }) }]);
    const { unmount } = renderRoutes(`/documents/${DOC}/edit?draft=${DRAFT}`, ROUTES);
    await waitFor(() => expect(location()).toBe(`/documents/new?draft=${DRAFT}`));
    unmount();
    vi.restoreAllMocks();

    mockApi([{ path: `/api/drafts/${DRAFT}`, body: changeDraft(undefined, { status: "ready_for_review" }) }]);
    renderRoutes(`/documents/${DOC}/edit?draft=${DRAFT}`, ROUTES);
    expect(await screen.findByText("Черновик больше нельзя редактировать")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Открыть предложение" })).toHaveAttribute("href", `/proposals/${DRAFT}`);
  });

  it("a draft the form cannot read continues in the raw editor", async () => {
    mockApi([{ path: `/api/drafts/${DRAFT}`, body: changeDraft(undefined, { document_fields: null }) }]);
    renderRoutes(`/documents/${DOC}/edit?draft=${DRAFT}`, ROUTES);
    expect(await screen.findByRole("link", { name: "Открыть исходный текст черновика" })).toHaveAttribute(
      "href",
      `/proposals/new?edit=${DRAFT}&raw=1`,
    );
  });

  it("old «Предложить изменение» links open the unified editor; `raw=1` keeps the raw editor with a way back", async () => {
    mockApi(editRoutes([{ path: `/api/drafts/${DRAFT}`, body: changeDraft() }]));
    const first = renderRoutes(`/proposals/new?document=${DOC}`, ROUTES);
    await waitFor(() => expect(location()).toBe(`/documents/${DOC}/edit`));
    first.unmount();

    const second = renderRoutes(`/proposals/new?edit=${DRAFT}`, ROUTES);
    await waitFor(() => expect(location()).toBe(`/documents/${DOC}/edit?draft=${DRAFT}`));
    second.unmount();

    renderRoutes(`/proposals/new?edit=${DRAFT}&raw=1`, ROUTES);
    expect(await screen.findByRole("heading", { name: "Редактирование черновика" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Открыть в редакторе с формой" })).toHaveAttribute(
      "href",
      `/documents/${DOC}/edit?draft=${DRAFT}`,
    );
    expect(location()).toBe(`/proposals/new?edit=${DRAFT}&raw=1`);
  });

  it("the way back to the form asks before raw edits are lost", async () => {
    mockApi([{ path: `/api/drafts/${DRAFT}`, body: changeDraft() }]);
    renderRoutes(`/proposals/new?edit=${DRAFT}&raw=1`, ROUTES);
    await userEvent.type(await screen.findByRole("textbox", { name: /Текст документа/ }), "x");
    await userEvent.click(screen.getByRole("link", { name: "Открыть в редакторе с формой" }));
    expect(location()).toBe(`/proposals/new?edit=${DRAFT}&raw=1`);
    await userEvent.click(screen.getByRole("button", { name: "Уйти без сохранения" }));
    await waitFor(() => expect(location()).toBe(`/documents/${DOC}/edit?draft=${DRAFT}`));
  });

  it("a new raw change asks before its text is lost", async () => {
    mockApi([{ path: `/api/documents/${DOC}`, body: arisDetail }]);
    renderRoutes(`/proposals/new?document=${DOC}&raw=1`, ROUTES);
    await userEvent.type(await screen.findByRole("textbox", { name: /Текст документа/ }), "x");
    await userEvent.click(screen.getByRole("link", { name: "Открыть в редакторе с формой" }));
    expect(await screen.findByRole("alertdialog", { name: "Есть несохранённые изменения" })).toBeInTheDocument();
    expect(location()).toBe(`/proposals/new?document=${DOC}&raw=1`);
  });
});
