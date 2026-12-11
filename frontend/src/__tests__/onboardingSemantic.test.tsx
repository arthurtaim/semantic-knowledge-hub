import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { OnboardingAcceptResult, OnboardingAiRun, OnboardingItemProfile, OnboardingSemanticView } from "../api/types";
import { AiRunPanel } from "../components/onboarding/AiRunPanel";
import { ExplorerPage } from "../pages/ExplorerPage";
import { mockApi, renderRoutes } from "./helpers";
import { BATCH, ROUTES, URL_BATCH, base, batch, batchRoute, detail, item } from "./onboardingFixtures";

/* Semantic import (AI Knowledge Onboarding 2.0), synthetic: the upload's analysis mode, the background AI run (polled
 * only while it works, its stop reason and «Продолжить»), bulk acceptance that previews (dry run) before it applies,
 * «Только спорные», the file's semantic profile with checkboxes and a per-file dry run, and the catalog's way in. */

afterEach(() => vi.restoreAllMocks());

function run(overrides: Partial<OnboardingAiRun> = {}): OnboardingAiRun {
  return {
    mode: "ai",
    available: true,
    state: "completed",
    phase: "done",
    documents: 2,
    done: 2,
    failed: 0,
    pending: 0,
    stale: 0,
    not_eligible: 0,
    calls: 3,
    batch_review_calls: 1,
    failures: 0,
    retries: 0,
    documents_limit: 20,
    batch_review_limit: 2,
    concurrency: 2,
    estimate_calls: 0,
    stop_code: null,
    reason: null,
    note: null,
    started_at: "2026-12-11T10:00:00Z",
    updated_at: "2026-12-11T10:01:00Z",
    finished_at: "2026-12-11T10:01:00Z",
    ...overrides,
  };
}

const SECOND = "bbbbbbbbbbbbbbbb";

function view(overrides: Partial<OnboardingSemanticView> = {}): OnboardingSemanticView {
  return {
    batch_id: BATCH,
    revision: 7,
    run: run(),
    summary: { documents: 2, parsed: 2, duplicates: 0, errors: 0, ai_done: 2, ai_failed: 0, ai_pending: 0, types: { dataset: 2 }, tags: 1, entities: 2, relations: 0, doc_relations: 0, disputed: 1 },
    entities: [
      { entity_id: "be:1", key: null, kind: "system", kind_label: "Система", name: "Учебная АБС", aliases: [], status: "new", existing_id: null, documents: [{ item_id: "aaaaaaaaaaaaaaaa", path: "profile.md", quote: "Учебная АБС выгружает" }] },
      { entity_id: "be:2", key: null, kind: "system", kind_label: "Система", name: "Учебная АБС-2", aliases: [], status: "new", existing_id: null, documents: [{ item_id: SECOND, path: "second.md", quote: "АБС-2" }] },
    ],
    merges: [
      { merge_id: "m1", entity_ids: ["be:1", "be:2"], names: ["Учебная АБС", "Учебная АБС-2"], basis: "similar_name", evidence: [], model_verdict: "same", model_reason: "одно описание", decision: "pending" },
    ],
    relations: [],
    doc_relations: [],
    conflicts: [{ kind: "negation", message: "Файл отрицает выгрузку.", item_ids: [SECOND], relation_ids: [], quotes: [], origin: "rules" }],
    tags: [{ tag: "выгрузка", kind: "topic", count: 2, variants: [], existing: false, item_ids: ["aaaaaaaaaaaaaaaa", SECOND] }],
    ...overrides,
  };
}

const twoFiles = () => [item({}), item({ item_id: SECOND, display_name: "second.md", path: "second.md", revision: 3 })];

describe("upload — the analysis mode", () => {
  const caps = (semantic: boolean) => ({
    path: /\/api\/onboarding\/capabilities$/,
    body: { formats: [".md", ".zip"], parsers: {}, upload_mb: 20, expanded_mb: 100, max_files: 200, file_mb: 10, ttl_hours: 72, ai_available: semantic, ai_items_per_batch: 20, ai_semantic_available: semantic, ai_concurrency: 2, ai_batch_review_calls: 3, ai_model: "scripted-model" },
  });
  const rest = base.filter((r) => !String(r.path).includes("capabilities"));

  it("«AI-анализ» is the default, shows the limits and is sent as ai_mode; the basic mode says it is rules only", async () => {
    const calls = mockApi([caps(true), ...rest, { method: "POST", path: /\/api\/onboarding\/batches$/, status: 201, body: batch([item({})]) }, batchRoute(batch([item({})]))]);
    renderRoutes("/documents/onboarding", ROUTES);
    const ai = await screen.findByRole("radio", { name: "AI-анализ — рекомендуемый" });
    expect(ai).toBeChecked();
    expect(screen.getByText(/до 20 документов в пакете, сверка пакета — до 3 вызовов модели, одновременно 2; модель scripted-model/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("radio", { name: "Только базовый анализ" }));
    expect(screen.getByText(/детерминированный, только по правилам/)).toBeInTheDocument();
    expect(screen.getByText(/Смыслового анализа нет/)).toBeInTheDocument();
    await userEvent.click(ai);
    await userEvent.upload(screen.getByLabelText("Выбрать файлы или ZIP") as HTMLInputElement, new File(["# A"], "a.md", { type: "text/markdown" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && /\/batches$/.test(c.url))).toBe(true));
    const form = calls.find((c) => c.method === "POST" && /\/batches$/.test(c.url))?.body as FormData;
    expect(form.get("ai_mode")).toBe("ai");
  });

  it("without a model the AI option is disabled with the reason, and the upload is basic", async () => {
    const calls = mockApi([caps(false), ...rest, { method: "POST", path: /\/api\/onboarding\/batches$/, status: 201, body: batch([item({})]) }, batchRoute(batch([item({})]))]);
    renderRoutes("/documents/onboarding", ROUTES);
    const ai = await screen.findByRole("radio", { name: "AI-анализ — рекомендуемый" });
    expect(ai).toBeDisabled();
    expect(screen.getByRole("radio", { name: "Только базовый анализ" })).toBeChecked();
    expect(screen.getByText("AI-анализ недоступен: модель не подключена. Пакет будет разобран только по правилам.")).toBeInTheDocument();
    await userEvent.upload(screen.getByLabelText("Выбрать файлы или ZIP") as HTMLInputElement, new File(["# A"], "a.md", { type: "text/markdown" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && /\/batches$/.test(c.url))).toBe(true));
    expect((calls.find((c) => c.method === "POST" && /\/batches$/.test(c.url))?.body as FormData).get("ai_mode")).toBe("basic");
  });
});

describe("AiRunPanel", () => {
  it("polls while the run works, shows the stop reason and «Продолжить», and polls no more once it stopped", async () => {
    const answers = [
      run({ state: "running", phase: "profiles", done: 1, pending: 1, calls: 1, finished_at: null }),
      run({ state: "stopped", phase: "profiles", done: 1, pending: 1, calls: 2, failures: 1, stop_code: "rate_limited", reason: "Модель ограничила частоту запросов: анализ остановлен.", estimate_calls: 2 }),
      // after «Продолжить»
      run({ state: "running", phase: "profiles", done: 1, pending: 1, calls: 3, failures: 1, finished_at: null }),
    ];
    let polls = 0;
    const calls = mockApi([
      { path: new RegExp(`/api/onboarding/batches/${BATCH}/ai-run$`), body: () => answers[Math.min(polls++, answers.length - 1)] },
      { method: "POST", path: new RegExp(`/api/onboarding/batches/${BATCH}/ai-run$`), body: run({ state: "running", phase: "profiles", done: 1, pending: 1, calls: 2, finished_at: null }) },
    ]);
    const onChanged = vi.fn();
    const { container } = render(
      <AiRunPanel batchId={BATCH} run={run({ state: "running", phase: "profiles", done: 0, pending: 2, calls: 0, finished_at: null })} available locked={false} onChanged={onChanged} pollMs={10} />,
    );
    expect(screen.getByRole("button", { name: "Пауза" })).toBeInTheDocument();
    expect(await screen.findByText("Модель ограничила частоту запросов: анализ остановлен.", { exact: false })).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("остановлен · профили документов");
    expect(screen.getByText(/Вызовов модели 2 \(ошибок 1, повторов 0\)/)).toBeInTheDocument();
    expect(onChanged).toHaveBeenCalledTimes(1);
    const before = calls.filter((c) => c.method === "GET").length;
    expect(before).toBe(2);
    await new Promise((r) => setTimeout(r, 60));
    expect(calls.filter((c) => c.method === "GET").length).toBe(before); // stopped: no more polling
    expect(container.textContent).not.toMatch(/%/); // no confidence (or any) percentages
    await userEvent.click(screen.getByRole("button", { name: "Продолжить" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST")).toBe(true));
    expect(calls.find((c) => c.method === "POST")?.body).toEqual({ action: "start" });
    expect(await screen.findByRole("button", { name: "Пауза" })).toBeInTheDocument();
  });

  it("«Остановить анализ» sends cancel", async () => {
    const calls = mockApi([{ method: "POST", path: /\/ai-run$/, body: run({ state: "cancelled", phase: "profiles", done: 1, pending: 1 }) }]);
    const onChanged = vi.fn();
    render(<AiRunPanel batchId={BATCH} run={run({ state: "paused", phase: "profiles", done: 1, pending: 1 })} available locked={false} onChanged={onChanged} />);
    await userEvent.click(screen.getByRole("button", { name: "Остановить анализ" }));
    await waitFor(() => expect(onChanged).toHaveBeenCalled());
    expect(calls[0]?.body).toEqual({ action: "cancel" });
  });
});

describe("the batch with a semantic view", () => {
  const routes = (accept: (body: { dry_run: boolean }) => OnboardingAcceptResult) => [
    ...base,
    batchRoute(batch(twoFiles(), { ai_run: run() })),
    { path: /\/semantic$/, body: view() },
    {
      method: "POST",
      path: /\/accept$/,
      respond: (init: RequestInit | undefined) =>
        new Response(JSON.stringify(accept(JSON.parse(String(init?.body)) as { dry_run: boolean })), { status: 200, headers: { "Content-Type": "application/json" } }),
    },
  ];
  const result = (dryRun: boolean): OnboardingAcceptResult => ({
    dry_run: dryRun,
    items: [
      {
        item_id: "aaaaaaaaaaaaaaaa",
        path: "profile.md",
        changes: [{ part: "fields", name: "owner", label: "Владелец", value: "data-team", previous: null }],
        skipped: [{ part: "relations", name: "АБС читает из DWH", reason: "оспорена (second.md): примите вручную, указав причину" }],
        revision: dryRun ? 1 : 2,
        refused: null,
      },
    ],
    changes: 1,
    skipped: 1,
    refused: 0,
  });

  it("«Принять совместимое» previews (dry run) in a dialog, then applies with the revisions", async () => {
    const calls = mockApi(routes((body) => result(body.dry_run)));
    renderRoutes(URL_BATCH, ROUTES);
    await userEvent.click(await screen.findByRole("checkbox", { name: "Выбрать «profile.md»" }));
    await userEvent.click(screen.getByRole("button", { name: "Принять совместимое для выбранных (1)" }));
    const dialog = await screen.findByRole("dialog", { name: "Принять совместимое для выбранных (1)" });
    expect(await within(dialog).findByText(/Будет принято предложений: 1/)).toBeInTheDocument();
    expect(within(dialog).getByText(/оспорена \(second\.md\): примите вручную, указав причину/)).toBeInTheDocument();
    const accepts = () => calls.filter((c) => c.method === "POST" && c.url.endsWith("/accept"));
    expect(accepts()).toHaveLength(1);
    expect(accepts()[0]?.body).toEqual({ item_ids: ["aaaaaaaaaaaaaaaa"], dry_run: true });
    await userEvent.click(within(dialog).getByRole("button", { name: "Применить (1)" }));
    await waitFor(() => expect(accepts()).toHaveLength(2));
    expect(accepts()[1]?.body).toEqual({ item_ids: ["aaaaaaaaaaaaaaaa"], dry_run: false, expected_revisions: { aaaaaaaaaaaaaaaa: 1 } });
    expect(await screen.findByText(/Принято предложений: 1/)).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("«Только спорные» keeps the files of the conflicts; «Сущности и связи» decides a merge under the view's revision", async () => {
    const calls = mockApi([...routes((body) => result(body.dry_run)), { method: "POST", path: /\/merges\/m1$/, body: view({ merges: [{ ...view().merges[0]!, decision: "accepted" }] }) }]);
    renderRoutes(URL_BATCH, ROUTES);
    expect(await screen.findByRole("button", { name: "second.md" })).toBeInTheDocument();
    await userEvent.click(await screen.findByRole("checkbox", { name: /Только спорные \(1\)/ }));
    expect(screen.queryByRole("button", { name: "profile.md" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "second.md" })).toBeInTheDocument();
    expect(screen.getByText(/спорных 1/)).toBeInTheDocument();

    await userEvent.click(screen.getByRole("radio", { name: "Сущности и связи" }));
    expect(screen.getByText("Файл отрицает выгрузку.", { exact: false })).toBeInTheDocument();
    const merges = screen.getByRole("list", { name: "Предложения объединить сущности" });
    expect(within(merges).getByText(/модель считает, что это одна сущность: одно описание/)).toBeInTheDocument();
    await userEvent.click(within(merges).getByRole("button", { name: "Это одна сущность" }));
    await waitFor(() => expect(calls.some((c) => c.url.endsWith("/merges/m1"))).toBe(true));
    expect(calls.find((c) => c.url.endsWith("/merges/m1"))?.body).toEqual({ decision: "accepted", expected_revision: 7 });
    expect(await within(screen.getByRole("list", { name: "Предложения объединить сущности" })).findByText("вы решили: одна сущность")).toBeInTheDocument();
  });
});

describe("«Предварительный граф»", () => {
  it("draws the graph of the chosen layer with the server's note that it is not stored", async () => {
    const node = (id: string, label: string, kind: string) => ({ id, kind, label, document_id: null, doc_type: null, status: "draft", owner: null, source_kind: "local_markdown", revision: null, version: null, url: null, synthetic: false, expires_at: null, degree: 1 });
    const edge = { id: "r1", source: "be:1", target: "be:2", type: "reads_from", origin: "ai_suggestion", verified: false, declared_in: null, field: null, path: "profile.md", revision: null, status: "candidate", expires_at: null, feedback: null, provenance: ["Учебная АБС читает из АБС-2"] };
    const note = "Предварительный граф: гипотезы пакета, в базу знаний и граф не записывается.";
    const calls = mockApi([
      ...base,
      batchRoute(batch(twoFiles(), { ai_run: run() })),
      { path: /\/semantic$/, body: view() },
      { path: /\/graph\?layer=entities$/, body: { preliminary: true, note, nodes: [node("be:1", "Учебная АБС", "source_system"), node("be:2", "Учебная АБС-2", "source_system")], edges: [edge] } },
      { path: /\/graph\?layer=documents$/, body: { preliminary: true, note, nodes: [], edges: [] } },
    ]);
    renderRoutes(URL_BATCH, ROUTES);
    await userEvent.click(await screen.findByRole("radio", { name: "Предварительный граф" }));
    const graph = await screen.findByRole("region", { name: "Предварительный граф пакета" });
    expect(await within(graph).findByText(note)).toBeInTheDocument();
    expect(within(graph).getByRole("radio", { name: "Сущности" })).toBeChecked();
    await userEvent.click(within(graph).getByRole("radio", { name: "Документы" }));
    expect(await within(graph).findByText("Связей между документами пакета не найдено.")).toBeInTheDocument();
    expect(calls.filter((c) => c.url.includes("/graph?")).map((c) => c.url.split("?")[1])).toEqual(["layer=entities", "layer=documents"]);
  });
});

describe("ItemInspector — the semantic profile", () => {
  const profile: OnboardingItemProfile = {
    version: "p1",
    stale: false,
    temporal: "current",
    temporal_quote: "сейчас выгружает",
    tags: [{ tag: "выгрузка", canonical: "выгрузка", kind: "topic", reason: "", quote: "выгрузка", existing: false }],
    terms: [],
    entities: [
      { entity_id: "e1", name: "Учебная АБС", kind: "system", kind_label: "Система", aliases: [], quote: "Учебная АБС", key: null, status: "new", existing_id: null, selectable: true, unresolved_reason: null, selected_by_user: false },
      { entity_id: "e2", name: "Хранилище", kind: "system", kind_label: "Система", aliases: [], quote: "Хранилище", key: null, status: "ambiguous", existing_id: null, selectable: false, unresolved_reason: "несколько сущностей с таким именем", selected_by_user: false },
    ],
    doc_relations: [],
    constraints: [],
    ambiguities: [],
    template_note: null,
    dropped: { tags: 1 },
  };
  const fields = [
    { field: "title", value: "Synthetic dataset profile", origin: "parser" as const, confidence: null, evidence: [], needs_review: true, note: "" },
    { field: "title", value: "Synthetic dataset profile", origin: "model" as const, confidence: 0.9, evidence: [], needs_review: true, note: "" },
    { field: "owner", value: "data-team", origin: "model" as const, confidence: 0.6, evidence: [{ file: "profile.md", line: null, snippet: "Владелец: data-team", document_id: null }], needs_review: true, note: "" },
  ];

  it("chooses entities by checkbox, shows the model next to the field once, never a percentage, and saves with the revision", async () => {
    const calls = mockApi([
      ...base,
      batchRoute(batch([item({})], { ai_run: run() })),
      { path: /\/semantic$/, body: view() },
      { path: /\/items\/aaaaaaaaaaaaaaaa$/, body: detail({ fields, profile }) },
      { method: "PATCH", path: /\/items\/aaaaaaaaaaaaaaaa$/, body: detail({ fields, profile, revision: 2 }) },
    ]);
    renderRoutes(URL_BATCH, ROUTES);
    await userEvent.click(await screen.findByRole("button", { name: "profile.md" }));
    const panel = await screen.findByRole("region", { name: "Файл profile.md" });
    expect(await within(panel).findByRole("heading", { name: "Смысловой профиль" })).toBeInTheDocument();
    expect(panel.textContent).not.toMatch(/%|уверенность/);
    // the same title from the model is not listed again; the owner is shown next to the empty field
    expect(within(panel).queryAllByText("Synthetic dataset profile")).toHaveLength(0); // the title is in the input only
    expect(within(panel).getByText("data-team")).toBeInTheDocument();
    expect(within(panel).getAllByRole("button", { name: "Принять" })).toHaveLength(1);
    const abs = within(panel).getByRole("checkbox", { name: /Учебная АБС — Система, новая/ });
    expect(abs).not.toBeChecked();
    expect(within(panel).getByRole("checkbox", { name: /Хранилище — Система/ })).toBeDisabled();
    expect(within(panel).getByText(/Нельзя объявить: несколько сущностей с таким именем/)).toBeInTheDocument();
    expect(within(panel).getByText(/Отброшено сервером .*теги — 1/)).toBeInTheDocument();
    await userEvent.click(abs);
    await userEvent.click(within(panel).getByRole("button", { name: "Сохранить решения" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PATCH")).toBe(true));
    expect(calls.find((c) => c.method === "PATCH")?.body).toEqual({
      expected_revision: 1,
      fields: {},
      selected_links: [],
      selected_entities: ["e1"],
      selected_doc_relations: [],
      reviewed: true,
    });
  });

  it("«Принять всё совместимое» for one file: an inline dry run, then «Применить» with the file's revision", async () => {
    const accept = (dryRun: boolean): OnboardingAcceptResult => ({
      dry_run: dryRun,
      items: [{ item_id: "aaaaaaaaaaaaaaaa", path: "profile.md", changes: [{ part: "entities", name: "e1", label: "Учебная АБС (Система)" }], skipped: [{ part: "entities", name: "Хранилище", reason: "несколько сущностей с таким именем" }], revision: 1, refused: null }],
      changes: 1,
      skipped: 1,
      refused: 0,
    });
    const calls = mockApi([
      ...base,
      batchRoute(batch([item({})], { ai_run: run() })),
      { path: /\/semantic$/, body: view() },
      { path: /\/items\/aaaaaaaaaaaaaaaa$/, body: detail({ fields, profile }) },
      {
        method: "POST",
        path: /\/accept$/,
        respond: (init: RequestInit | undefined) =>
          new Response(JSON.stringify(accept((JSON.parse(String(init?.body)) as { dry_run: boolean }).dry_run)), { status: 200, headers: { "Content-Type": "application/json" } }),
      },
    ]);
    renderRoutes(URL_BATCH, ROUTES);
    await userEvent.click(await screen.findByRole("button", { name: "profile.md" }));
    const panel = await screen.findByRole("region", { name: "Файл profile.md" });
    await userEvent.click(await within(panel).findByRole("button", { name: "Принять всё совместимое" }));
    const preview = await within(panel).findByRole("region", { name: "Что будет принято" });
    expect(within(preview).getByText("Учебная АБС (Система)")).toBeInTheDocument();
    expect(within(preview).getByText(/Пропущено — Сущность «Хранилище»: несколько сущностей с таким именем/)).toBeInTheDocument();
    const accepts = () => calls.filter((c) => c.method === "POST" && c.url.endsWith("/accept"));
    expect(accepts().map((c) => c.body)).toEqual([{ item_ids: ["aaaaaaaaaaaaaaaa"], dry_run: true }]);
    await userEvent.click(within(preview).getByRole("button", { name: "Применить (1)" }));
    await waitFor(() => expect(accepts()).toHaveLength(2));
    expect(accepts()[1]?.body).toEqual({ item_ids: ["aaaaaaaaaaaaaaaa"], dry_run: false, expected_revisions: { aaaaaaaaaaaaaaaa: 1 } });
    expect(await within(panel).findByText(/Принято предложений: 1/)).toBeInTheDocument();
  });
});

describe("the catalog's way in", () => {
  it("«Импортировать документы» in the toolbar and in the empty base", async () => {
    mockApi([{ path: "/api/documents/tree", body: { total: 0, attention_total: 0, sections: [], documents: {} } }]);
    renderRoutes("/documents?view=overview", { "/documents": <ExplorerPage /> });
    expect(await screen.findByText("В базе пока нет документов")).toBeInTheDocument();
    const links = screen.getAllByRole("link", { name: "Импортировать документы" });
    expect(links).toHaveLength(2);
    for (const link of links) expect(link).toHaveAttribute("href", "/documents/onboarding");
  });
});
