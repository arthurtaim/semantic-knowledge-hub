import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { mockApi, renderRoutes } from "./helpers";
import { BATCH, ROUTES, URL_BATCH, item, batch, detail, base, batchRoute } from "./onboardingFixtures";

/* M8 «Массовый импорт» — the stage-2 backend errors, said honestly: the staging quota and a full staging, a busy
 * analyser, an exact copy that cannot return to the import, and a confirm interrupted half-way («создано N из M»,
 * the SAME request is repeated so nothing is duplicated). */

afterEach(() => vi.restoreAllMocks());

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
const error = (status: number, code: string, message: string, details: object = {}) => json({ code, message, request_id: "t", details }, status);
const uploadRoutes = (respond: () => Response) => [
  ...base,
  { method: "POST", path: /\/api\/onboarding\/batches$/, respond },
  batchRoute(batch([item({})])),
];

describe("upload: staging quota, full staging, busy analyser", () => {
  it("the personal quota: what is used, the limit, what to do — and no pointless retry", async () => {
    const message = "Во временном хранилище уже 290 МБ ваших пакетов, этот добавил бы 15 МБ — лимит 300 МБ. Создайте черновики по готовым пакетам и отмените их (или отмените ненужные) — место освободится сразу. Ничего не сохранено.";
    mockApi(uploadRoutes(() => error(413, "staging_quota_exceeded", message, { used_mb: 290, limit_mb: 300, needed_mb: 15 })));
    renderRoutes("/documents/onboarding", ROUTES);
    await userEvent.upload(await screen.findByLabelText("Выбрать файлы или ZIP"), new File(["# x"], "a.md", { type: "text/markdown" }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Лимит ваших пакетов во временном хранилище исчерпан");
    expect(alert).toHaveTextContent(message);
    expect(within(alert).queryByRole("button", { name: "Повторить загрузку" })).not.toBeInTheDocument();
  });

  it.each([
    ["staging_full", 503, "Временное хранилище импорта заполнено", "Временное хранилище импорта заполнено (990 из 1000 МБ). Повторите позже. Ничего не сохранено."],
    ["onboarding_busy", 503, "Сервер занят разбором других пакетов", "Сервер сейчас разбирает другие пакеты: повторите загрузку через минуту. Ничего не сохранено."],
  ])("%s: an honest title and «Повторить загрузку» sends the same files again", async (code, status, title, message) => {
    let attempts = 0;
    const calls = mockApi(uploadRoutes(() => (++attempts === 1 ? error(status, code, message, { retryable: true }) : json(batch([item({})]), 201))));
    renderRoutes("/documents/onboarding", ROUTES);
    await userEvent.upload(await screen.findByLabelText("Выбрать файлы или ZIP"), new File(["# x"], "отчёт.md", { type: "text/markdown" }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(title);
    expect(alert).toHaveTextContent(message);
    await userEvent.click(within(alert).getByRole("button", { name: "Повторить загрузку" }));
    await waitFor(() => expect(screen.getByTestId("location").textContent).toContain(`batch=${BATCH}`));
    const posts = calls.filter((c) => c.method === "POST");
    expect(posts).toHaveLength(2);
    expect(((posts[1]?.body as FormData).getAll("files")[0] as File).name).toBe("отчёт.md");
  });
});

describe("an exact copy cannot return to the import", () => {
  it("«Вернуть в импорт» on a duplicate shows the server's reason", async () => {
    const copy = item({ parse_status: "duplicate", status: "skipped", proposed_operation: "skip", excluded: true });
    mockApi([
      ...base,
      batchRoute(batch([copy])),
      { path: /\/items\/aaaaaaaaaaaaaaaa$/, body: detail({ ...copy, decisions: { excluded: true, operation: null, fields: {}, selected_links: null, reviewed: false } }) },
      { method: "PATCH", path: /\/items\/aaaaaaaaaaaaaaaa$/, respond: () => error(422, "item_duplicate", "Это точная копия (см. «Дубликаты»): второй черновик по ней не создаётся. Правьте первый файл или открытый черновик.") },
    ]);
    renderRoutes(URL_BATCH, ROUTES);
    await userEvent.click(await screen.findByRole("button", { name: "profile.md" }));
    const panel = await screen.findByRole("region", { name: "Файл profile.md" });
    await userEvent.click(await within(panel).findByRole("button", { name: "Вернуть в импорт" }));
    expect(await within(panel).findByText(/Это точная копия \(см. «Дубликаты»\): второй черновик по ней не создаётся/)).toBeInTheDocument();
  });
});

describe("a confirm interrupted half-way", () => {
  const A = item({});
  const B = item({ item_id: "bbbbbbbbbbbbbbbb", path: "b.md", display_name: "b.md" });
  const C = item({ item_id: "cccccccccccccccc", path: "c.md", display_name: "c.md" });
  const plan = {
    batch_id: BATCH,
    revision: 1,
    fingerprint: "f".repeat(64),
    planned: [A, B, C].map((i) => ({ item_id: i.item_id, path: i.path, operation: "create", document_id: null, title: "T", template_id: "dataset", related_ids: [], errors: [] })),
    blocked: [],
    skipped: [],
    creates: 3,
    updates: 0,
    index_unchanged: true,
  };
  const done = (i: typeof A, n: number) => ({ ...i, status: "draft_created" as const, outcome: { state: "draft_created" as const, proposal_id: `p${n}`, document_id: `SEM-DOC-0${n}`, operation: "create" as const, code: null, message: null } });

  it("says «создано 2 из 3», keeps the plan, shows the drafts that exist and repeats the SAME request", async () => {
    let current = batch([A, B, C]);
    let attempts = 0;
    const calls = mockApi([
      ...base,
      batchRoute(() => current),
      { method: "POST", path: /\/preview$/, body: plan },
      {
        method: "POST",
        path: /\/confirm$/,
        respond: () => {
          attempts += 1;
          if (attempts === 1) {
            current = batch([done(A, 1), done(B, 2), C]);
            return error(500, "confirm_interrupted", "Подтверждение прервано (внутренняя ошибка сервера): черновики уже созданы для 2 из 3 файлов, остальные не созданы. Повторите «Создать черновики» — уже созданные черновики не продублируются.", {
              retryable: true,
              created: 2,
              pending: 1,
              created_item_ids: [A.item_id, B.item_id],
            });
          }
          current = batch([done(A, 1), done(B, 2), done(C, 3)], { state: "confirmed" });
          return json({ batch_id: BATCH, state: "confirmed", outcomes: { [A.item_id]: done(A, 1).outcome, [B.item_id]: done(B, 2).outcome, [C.item_id]: done(C, 3).outcome }, created: 3, failed: 0, replayed: false });
        },
      },
    ]);
    renderRoutes(URL_BATCH, ROUTES);
    await userEvent.click(await screen.findByRole("button", { name: "Выбрать готовые (3)" }));
    await userEvent.click(screen.getByRole("button", { name: "Проверить выбор (3)" }));
    await userEvent.click(await screen.findByRole("button", { name: "Создать черновики (3)" }));
    const status = await screen.findByText(/Подтверждение прервано: создано черновиков 2 из 3/);
    expect(status).toHaveTextContent("остальные 1 не созданы");
    expect(status).toHaveTextContent("Повторите «Создать черновики» — уже созданные черновики не продублируются.");
    // the drafts that exist are linked at once (stored outcomes), the plan stays for the repeat
    const results = await screen.findByRole("region", { name: "Результат создания черновиков" });
    expect(await within(results).findByRole("link", { name: "черновик SEM-DOC-02" })).toHaveAttribute("href", "/proposals/p2");
    const again = within(screen.getByRole("region", { name: "План создания черновиков" })).getByRole("button", { name: "Повторить создание черновиков (3)" });
    await waitFor(() => expect(again).toHaveFocus());
    await userEvent.click(again);
    expect(await within(results).findByRole("link", { name: "черновик SEM-DOC-03" })).toBeInTheDocument();
    const confirms = calls.filter((c) => c.url.endsWith("/confirm")).map((c) => c.body as { idempotency_key: string; fingerprint: string; item_ids: string[] });
    expect(confirms).toHaveLength(2);
    expect(confirms[1]).toEqual(confirms[0]); // the same key, fingerprint and files: the server resumes, nothing doubles
  });

  it("a busy storage keeps the plan too and says to repeat in a few seconds", async () => {
    mockApi([
      ...base,
      batchRoute(batch([A])),
      { method: "POST", path: /\/preview$/, body: { ...plan, planned: plan.planned.slice(0, 1), creates: 1 } },
      { method: "POST", path: /\/confirm$/, respond: () => error(503, "storage_busy", "Хранилище занято другой операцией (например, резервным копированием) — изменения не сохранены. Повторите через несколько секунд.", { retryable: true }) },
    ]);
    renderRoutes(URL_BATCH, ROUTES);
    await userEvent.click(await screen.findByRole("checkbox", { name: "Выбрать «profile.md»" }));
    await userEvent.click(screen.getByRole("button", { name: "Проверить выбор (1)" }));
    await userEvent.click(await screen.findByRole("button", { name: "Создать черновики (1)" }));
    expect(await screen.findByText(/Хранилище занято другой операцией.*Повторите «Создать черновики»/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Повторить создание черновиков (1)" })).toBeEnabled();
  });
});
