import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { LAYOUT_KEY } from "../lib/editorLayout";
import { DocumentCreatePage } from "../pages/DocumentCreatePage";
import { ProposalEditorPage } from "../pages/ProposalEditorPage";
import { arisDetail, checkResponse, NEW_DOC_BODY, NEW_DOC_ID, newDocumentProposal, proposal, templates } from "./fixtures";
import { memoryStorage, mockApi, mockViewport, renderRoutes, type MockRoute } from "./helpers";

/*
 * The document editor's usability fixes: «Описание» and «Причина / цель документа» are growing multi-line fields
 * with «Развернуть»; the Markdown workspace has three views («Текст», «Текст и просмотр», «Просмотр») with a
 * splitter, remembered in this browser; «Развернуть редактор» lays the workspace over the window. The proposal
 * editor's «Причина изменения» is the same multi-line field.
 */

const CREATE = { "/documents/new": <DocumentCreatePage /> };

function draftRoutes(extra: MockRoute[] = []): MockRoute[] {
  return [
    ...extra,
    { path: `/api/drafts/${NEW_DOC_ID}`, body: newDocumentProposal() },
    { path: /^\/api\/authoring\/templates(\?include_hidden=true)?$/, body: templates },
    { method: "POST", path: "/api/authoring/check", body: checkResponse() },
  ];
}

async function openDraft(extra: MockRoute[] = []) {
  const calls = mockApi(draftRoutes(extra));
  const view = renderRoutes(`/documents/new?draft=${NEW_DOC_ID}`, CREATE);
  const body = (await screen.findByRole("textbox", { name: /Markdown/ })) as HTMLTextAreaElement;
  return { calls, view, body };
}

const panes = () => document.querySelector<HTMLElement>(".authoring__panes") as HTMLElement;
const stored = () => JSON.parse(window.localStorage.getItem(LAYOUT_KEY) ?? "null") as unknown;

let storage: Storage;
beforeEach(() => {
  storage = memoryStorage();
  vi.stubGlobal("localStorage", storage);
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("Metadata: description and reason", () => {
  it("are multi-line fields that keep a long text in full and save it", async () => {
    const { calls } = await openDraft([{ method: "PUT", path: `/api/drafts/${NEW_DOC_ID}`, body: newDocumentProposal({ edit_version: 2 }) }]);
    const summary = screen.getByRole("textbox", { name: "Описание" }) as HTMLTextAreaElement;
    const reason = screen.getByRole("textbox", { name: /Причина \/ цель/ }) as HTMLTextAreaElement;
    expect(summary.tagName).toBe("TEXTAREA");
    expect(reason.tagName).toBe("TEXTAREA");
    expect(screen.getByRole("button", { name: "Развернуть поле «Описание»" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Развернуть поле «Причина / цель документа»" })).toBeInTheDocument();

    const longSummary = "Витрина собирает клиентские метрики. ".repeat(24).trim(); // ~900 characters
    const longReason = `Зачем:\n${"Нужно описать источники, расписание и проверки качества. ".repeat(30).trim()}\n— и владельцев.`;
    fireEvent.change(summary, { target: { value: longSummary } });
    fireEvent.change(reason, { target: { value: longReason } });
    expect(summary).toHaveValue(longSummary);
    expect(reason).toHaveValue(longReason);
    expect(screen.getByText(`${longSummary.length} / 1000`, { exact: false })).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Сохранить черновик" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PUT")).toBe(true));
    const put = calls.find((c) => c.method === "PUT")?.body as { reason: string; metadata: { summary?: string } };
    expect(put.reason).toBe(longReason);
    expect(put.metadata.summary).toBe(longSummary);
  });

  it("Enter in the reason is a line break; a too short reason still blocks saving and gets the focus", async () => {
    const { calls } = await openDraft();
    const reason = screen.getByRole("textbox", { name: /Причина \/ цель/ }) as HTMLTextAreaElement;
    await userEvent.clear(reason);
    await userEvent.type(reason, "a{Enter}");
    expect(reason).toHaveValue("a\n");
    expect(calls.some((c) => c.method === "PUT")).toBe(false);
    await userEvent.click(screen.getByRole("button", { name: "Сохранить черновик" }));
    expect(screen.getByText("Укажите причину или цель — не короче 3 символов.")).toBeInTheDocument();
    expect(reason).toHaveAttribute("aria-invalid", "true");
    await waitFor(() => expect(reason).toHaveFocus());
    expect(calls.some((c) => c.method === "PUT")).toBe(false);
  });
});

describe("Markdown workspace: views", () => {
  it("opens side by side on a wide screen and switches views without losing the text or the selection", async () => {
    mockViewport(1400);
    const { body } = await openDraft();
    const views = screen.getByRole("group", { name: "Вид редактора" });
    expect(within(views).getAllByRole("radio").map((r) => r.closest("label")?.textContent)).toEqual([
      "Текст",
      "Текст и просмотр",
      "Просмотр",
    ]);
    expect(within(views).getByRole("radio", { name: "Текст и просмотр" })).toBeChecked();
    expect(panes()).toHaveAttribute("data-mode", "split");
    expect(screen.getByRole("separator", { name: "Граница между текстом и просмотром" })).toBeInTheDocument();

    act(() => {
      body.focus();
      body.setSelectionRange(2, 9);
    });
    await userEvent.click(within(views).getByRole("radio", { name: "Просмотр" }));
    expect(panes()).toHaveAttribute("data-mode", "preview");
    expect(screen.queryByRole("separator")).toBeNull();
    // the textarea is only hidden: the same element, text and selection
    expect(body.isConnected).toBe(true);
    expect(screen.getByRole("textbox", { name: /Markdown/ })).toBe(body);
    expect(body).toHaveValue(NEW_DOC_BODY);
    expect([body.selectionStart, body.selectionEnd]).toEqual([2, 9]);

    await userEvent.click(within(views).getByRole("radio", { name: "Текст" }));
    expect(panes()).toHaveAttribute("data-mode", "edit");
    expect(screen.getByRole("textbox", { name: /Markdown/ })).toBe(body);
    expect([body.selectionStart, body.selectionEnd]).toEqual([2, 9]);
    expect(stored()).toEqual({ mode: "edit", ratio: 50 });
  });

  it("restores the remembered view and ratio; works without storage", async () => {
    mockViewport(1400);
    storage.setItem(LAYOUT_KEY, JSON.stringify({ mode: "split", ratio: 30 }));
    const first = await openDraft();
    expect(panes()).toHaveAttribute("data-mode", "split");
    expect(screen.getByRole("separator")).toHaveAttribute("aria-valuenow", "30");
    expect(panes().style.getPropertyValue("--md-split-left")).toBe("30fr");
    expect(panes().style.getPropertyValue("--md-split-right")).toBe("70fr");
    first.view.unmount();

    // storage that throws: the defaults apply, choices still work for the page
    vi.stubGlobal("localStorage", {
      getItem: () => {
        throw new Error("blocked");
      },
      setItem: () => {
        throw new Error("blocked");
      },
      removeItem: () => {
        throw new Error("blocked");
      },
    });
    await openDraft();
    expect(panes()).toHaveAttribute("data-mode", "split");
    await userEvent.click(screen.getByRole("radio", { name: "Просмотр" }));
    expect(panes()).toHaveAttribute("data-mode", "preview");
  });

  it("does not offer the split on a narrow screen: a remembered split shows «Текст»", async () => {
    mockViewport(800);
    storage.setItem(LAYOUT_KEY, JSON.stringify({ mode: "split", ratio: 40 }));
    const { body } = await openDraft();
    const views = screen.getByRole("group", { name: "Вид редактора" });
    expect(within(views).getAllByRole("radio")).toHaveLength(2);
    expect(within(views).queryByRole("radio", { name: "Текст и просмотр" })).toBeNull();
    expect(within(views).getByRole("radio", { name: "Текст" })).toBeChecked();
    expect(panes()).toHaveAttribute("data-mode", "edit");
    expect(screen.queryByRole("separator")).toBeNull();
    expect(stored()).toEqual({ mode: "split", ratio: 40 }); // not overwritten by the fallback

    await userEvent.click(within(views).getByRole("radio", { name: "Просмотр" }));
    expect(panes()).toHaveAttribute("data-mode", "preview");
    await userEvent.click(within(views).getByRole("radio", { name: "Текст" }));
    expect(screen.getByRole("textbox", { name: /Markdown/ })).toBe(body);
  });

  it("starts with «Текст» on a medium screen when nothing is remembered", async () => {
    mockViewport(1100);
    await openDraft();
    expect(screen.getByRole("radio", { name: "Текст" })).toBeChecked();
    expect(screen.getByRole("radio", { name: "Текст и просмотр" })).toBeEnabled();
  });
});

describe("Markdown workspace: the splitter", () => {
  it("moves by 5 % with ← / →, stays within 20–80 %, Home / End, double click returns to 50 %", async () => {
    mockViewport(1400);
    await openDraft();
    const splitter = screen.getByRole("separator", { name: "Граница между текстом и просмотром" });
    expect(splitter).toHaveAttribute("aria-orientation", "vertical");
    expect(splitter).toHaveAttribute("aria-valuemin", "20");
    expect(splitter).toHaveAttribute("aria-valuemax", "80");
    expect(splitter).toHaveAttribute("aria-valuenow", "50");
    expect(splitter).toHaveAttribute("aria-controls", "doc-source-pane");
    expect(document.getElementById("doc-source-pane")).not.toBeNull();

    act(() => splitter.focus());
    await userEvent.keyboard("{ArrowRight}");
    expect(splitter).toHaveAttribute("aria-valuenow", "55");
    await userEvent.keyboard("{ArrowLeft}{ArrowLeft}{ArrowLeft}{ArrowLeft}{ArrowLeft}{ArrowLeft}{ArrowLeft}{ArrowLeft}");
    expect(splitter).toHaveAttribute("aria-valuenow", "20");
    expect(stored()).toEqual({ mode: "split", ratio: 20 });
    await userEvent.keyboard("{End}{ArrowRight}");
    expect(splitter).toHaveAttribute("aria-valuenow", "80");
    await userEvent.keyboard("{Home}");
    expect(splitter).toHaveAttribute("aria-valuenow", "20");
    await userEvent.dblClick(splitter);
    expect(splitter).toHaveAttribute("aria-valuenow", "50");
    expect(panes().style.getPropertyValue("--md-split-left")).toBe("50fr");
  });

  it("follows the pointer while dragging (pointer capture) and clamps the ratio", async () => {
    mockViewport(1400);
    // jsdom has no PointerEvent: a MouseEvent with a pointer id is enough for React's pointer handlers.
    class TestPointerEvent extends MouseEvent {
      pointerId: number;
      constructor(type: string, init: PointerEventInit = {}) {
        super(type, init);
        this.pointerId = init.pointerId ?? 1;
      }
    }
    vi.stubGlobal("PointerEvent", TestPointerEvent);
    await openDraft();
    const splitter = screen.getByRole("separator");
    vi.spyOn(panes(), "getBoundingClientRect").mockReturnValue(DOMRect.fromRect({ x: 100, y: 0, width: 1000, height: 600 }));
    const captured: number[] = [];
    Object.assign(splitter, {
      setPointerCapture: (id: number) => captured.push(id),
      hasPointerCapture: () => captured.length > 0,
      releasePointerCapture: () => captured.pop(),
    });

    fireEvent.pointerDown(splitter, { pointerId: 7, button: 0, clientX: 600 });
    expect(captured).toEqual([7]);
    expect(panes()).toHaveClass("is-resizing");
    fireEvent.pointerMove(splitter, { pointerId: 7, clientX: 400 });
    expect(splitter).toHaveAttribute("aria-valuenow", "30");
    expect(panes().style.getPropertyValue("--md-split-left")).toBe("30fr");
    fireEvent.pointerMove(splitter, { pointerId: 7, clientX: 1200 }); // past the right edge
    expect(splitter).toHaveAttribute("aria-valuenow", "80");
    fireEvent.pointerMove(splitter, { pointerId: 7, clientX: 0 });
    expect(splitter).toHaveAttribute("aria-valuenow", "20");
    fireEvent.pointerMove(splitter, { pointerId: 7, clientX: 750 });
    expect(stored()).toBeNull(); // remembered when the drag ends
    fireEvent.pointerUp(splitter, { pointerId: 7, clientX: 750 });
    expect(captured).toEqual([]);
    expect(panes()).not.toHaveClass("is-resizing");
    expect(splitter).toHaveAttribute("aria-valuenow", "65");
    expect(stored()).toEqual({ mode: "split", ratio: 65 });
    // a move after the drag ended does nothing
    fireEvent.pointerMove(splitter, { pointerId: 7, clientX: 300 });
    expect(splitter).toHaveAttribute("aria-valuenow", "65");
  });
});

describe("Markdown workspace: «Развернуть редактор»", () => {
  it("lays the same workspace over the window, locks the page scroll and returns with Esc", async () => {
    mockViewport(1400);
    const { body } = await openDraft();
    const workspace = document.querySelector<HTMLElement>(".authoring__workspace") as HTMLElement;
    act(() => {
      body.focus();
      body.setSelectionRange(4, 4);
    });
    await userEvent.click(screen.getByRole("button", { name: "Развернуть редактор" }));
    expect(workspace).toHaveClass("md-workspace--expanded");
    expect(screen.getByRole("dialog", { name: "Текст документа" })).toBe(workspace);
    expect(workspace).toHaveAttribute("aria-modal", "true");
    expect(document.documentElement).toHaveClass("is-editor-expanded");
    const collapse = screen.getByRole("button", { name: "Свернуть редактор" });
    expect(collapse).toHaveTextContent("Свернуть");
    expect(collapse).toHaveFocus();
    // the same textarea, the same text and caret, the views still work
    expect(within(workspace).getByRole("textbox", { name: /Markdown/ })).toBe(body);
    expect(body.selectionStart).toBe(4);
    await userEvent.click(within(workspace).getByRole("radio", { name: "Просмотр" }));
    expect(panes()).toHaveAttribute("data-mode", "preview");

    await userEvent.keyboard("{Escape}");
    expect(workspace).not.toHaveClass("md-workspace--expanded");
    expect(workspace).not.toHaveAttribute("role");
    expect(document.documentElement).not.toHaveClass("is-editor-expanded");
    expect(screen.getByRole("textbox", { name: /Markdown/ })).toBe(body);
    expect(body).toHaveValue(NEW_DOC_BODY);
  });

  it("Esc in the table editor closes only the dialog, not the expanded editor", async () => {
    mockViewport(1400);
    await openDraft();
    await userEvent.click(screen.getByRole("button", { name: "Развернуть редактор" }));
    await userEvent.click(screen.getByRole("button", { name: "Таблица" }));
    expect(screen.getByRole("dialog", { name: "Новая таблица" })).toBeInTheDocument();
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("dialog", { name: "Новая таблица" })).toBeNull();
    expect(document.querySelector(".authoring__workspace")).toHaveClass("md-workspace--expanded");
    await userEvent.keyboard("{Escape}");
    expect(document.querySelector(".authoring__workspace")).not.toHaveClass("md-workspace--expanded");
  });

  it("leaves the page scroll unlocked when the editor goes away while expanded", async () => {
    mockViewport(1400);
    const { view } = await openDraft();
    await userEvent.click(screen.getByRole("button", { name: "Развернуть редактор" }));
    expect(document.documentElement).toHaveClass("is-editor-expanded");
    view.unmount();
    expect(document.documentElement).not.toHaveClass("is-editor-expanded");
  });
});

describe("Proposal editor: «Причина изменения»", () => {
  it("is a multi-line field: Enter does not submit, the whole reason is sent", async () => {
    const calls = mockApi([
      { path: "/api/documents/SEM-INT-ARIS-001", body: arisDetail },
      { method: "POST", path: "/api/drafts", status: 201, body: proposal() },
    ]);
    renderRoutes("/proposals/new?document=SEM-INT-ARIS-001&raw=1", { "/proposals/new": <ProposalEditorPage /> });
    await userEvent.type(await screen.findByRole("textbox", { name: "Текст документа" }), "x");
    const reason = screen.getByLabelText("Причина изменения") as HTMLTextAreaElement;
    expect(reason.tagName).toBe("TEXTAREA");
    await userEvent.type(reason, "Уточнить раздел{Enter}и пример");
    expect(calls.some((c) => c.method === "POST")).toBe(false);
    expect(reason).toHaveValue("Уточнить раздел\nи пример");
    expect(screen.getByRole("button", { name: "Развернуть поле «Причина изменения»" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Создать предложение" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST")).toBe(true));
    expect(calls.find((c) => c.method === "POST")?.body).toMatchObject({ reason: "Уточнить раздел\nи пример" });
  });

  it("edits the reason of a stored change draft in the large dialog", async () => {
    const ID = "a".repeat(32);
    const calls = mockApi([
      { path: `/api/drafts/${ID}`, body: proposal({ edit_version: 4 }) },
      { method: "PUT", path: `/api/drafts/${ID}`, body: proposal({ edit_version: 5 }) },
    ]);
    renderRoutes(`/proposals/new?edit=${ID}&raw=1`, { "/proposals/new": <ProposalEditorPage /> });
    await screen.findByRole("textbox", { name: /Текст документа/ });
    const reason = screen.getByLabelText("Причина изменения") as HTMLTextAreaElement;
    expect(reason.tagName).toBe("TEXTAREA");
    expect(reason).toHaveValue("Уточнение формулировки");
    await userEvent.click(screen.getByRole("button", { name: "Развернуть поле «Причина изменения»" }));
    const dialog = screen.getByRole("dialog", { name: "Причина изменения" });
    const big = within(dialog).getByRole("textbox");
    await waitFor(() => expect(big).toHaveFocus());
    await userEvent.type(big, "{End}\nПодробности для ревьюера.");
    await userEvent.click(within(dialog).getByRole("button", { name: "Готово" }));
    expect(reason).toHaveValue("Уточнение формулировки\nПодробности для ревьюера.");
    expect(reason).toHaveFocus();
    await userEvent.click(screen.getByRole("button", { name: "Сохранить черновик" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PUT")).toBe(true));
    expect(calls.find((c) => c.method === "PUT")?.body).toMatchObject({ reason: "Уточнение формулировки\nПодробности для ревьюера." });
  });

  it("expands the change editor over the window and back with Esc", async () => {
    mockApi([{ path: "/api/documents/SEM-INT-ARIS-001", body: arisDetail }]);
    renderRoutes("/proposals/new?document=SEM-INT-ARIS-001&raw=1", { "/proposals/new": <ProposalEditorPage /> });
    const editor = await screen.findByRole("textbox", { name: "Текст документа" });
    await userEvent.click(screen.getByRole("button", { name: "Развернуть редактор" }));
    const box = screen.getByRole("dialog", { name: "Текст документа" });
    expect(box).toHaveClass("change-editor", "md-workspace--expanded");
    expect(within(box).getByRole("textbox", { name: "Текст документа" })).toBe(editor);
    expect(within(box).getByRole("button", { name: "Таблица" })).toBeInTheDocument();
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.getByRole("textbox", { name: "Текст документа" })).toBe(editor);
  });
});
