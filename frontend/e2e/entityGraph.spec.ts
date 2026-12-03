import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { zip } from "./support/zip";

/*
 * M9 + M10 end to end on the integration_mock stack (@gitlab: loopback GitLab TEST DOUBLE, no model — the rule
 * extractor): upload a ZIP → the batch analysis proposes entity relations across the files → the person chooses ONE →
 * drafts → «Готово к ревью» → MR → merge (double) → sync → the relation is VERIFIED in «Предметные сущности», both
 * documents are in the document map, and the API returns the relation with its quote. The hypothesis the person did
 * not choose never becomes a fact. Synthetic files only; nothing here proves real-GitLab behaviour.
 */

const GITLAB = "http://127.0.0.1:8929";
const HEADERS = { "X-SKH-Client": "e2e" };
const u = Date.now().toString(36).toUpperCase().slice(-5);
const DATASET = `DATASET-E2E-${u}`;
const FLOW = `INT-E2E-${u}`;
const SYSTEM = `SYS-E2E-${u}`;

const DATASET_FILE = `---
id: DEMO-E2EDS-${u}
title: Синтетический датасет ${u}
type: dataset
status: approved
owner: demo-team
importance: t3
tags: [demo]
entities:
  - key: ${DATASET}
    kind: dataset
    name: Датасет E2E ${u}
---
# Датасет E2E ${u}

Синтетический датасет для сквозной проверки графа сущностей.
`;
const FLOW_FILE = `---
id: DEMO-E2EFLOW-${u}
title: Синтетический поток ${u}
type: integration
status: approved
owner: demo-team
importance: t3
tags: [demo]
---
# Поток ${u}

${FLOW} writes \`model_code\` into dataset ${DATASET} every night.

Integration ${FLOW} reads from system ${SYSTEM}.
`;

async function gitlabState(request: APIRequestContext): Promise<{ merge_requests: { iid: number }[] }> {
  return (await request.get(`${GITLAB}/__mock__/state`)).json();
}

async function approveThroughGitLab(page: Page, request: APIRequestContext, proposalId: string): Promise<void> {
  await page.goto(`/proposals/${proposalId}`);
  await page.getByRole("button", { name: "Отметить «Готово к ревью»" }).click();
  await page.getByRole("button", { name: "Отправить в GitLab" }).click();
  await expect(page.getByRole("link", { name: "Открыть Merge Request в GitLab" })).toBeVisible();
  const state = await gitlabState(request);
  const iid = state.merge_requests[state.merge_requests.length - 1]?.iid;
  expect(iid).toBeTruthy();
  await request.post(`${GITLAB}/__mock__/merge-requests/${iid}/merge`);
  await page.getByRole("button", { name: "Проверить статус в GitLab" }).click();
  await expect(page.getByText("GitLab подтвердил merge.")).toBeVisible();
}

test("@gitlab M9+M10: ZIP → relation hypotheses → choose one → review + merge + sync → verified in both views", async ({ page, request }) => {
  await request.post(`${GITLAB}/__mock__/reset`);
  // 1. upload and analyse
  await page.goto("/documents/onboarding");
  await page.setInputFiles("#onb-files", {
    name: "entities.zip",
    mimeType: "application/zip",
    buffer: zip({ "dataset.md": DATASET_FILE, "flow.md": FLOW_FILE }),
  });
  await expect(page).toHaveURL(/batch=[0-9a-f]{32}/, { timeout: 30_000 });

  // 2. the hypotheses across the files: unchecked; choose ONLY the writes_to relation
  await page.getByRole("button", { name: "flow.md" }).click();
  const panel = page.getByRole("region", { name: "Файл flow.md" });
  const hypotheses = panel.getByRole("list", { name: "Связи сущностей (гипотезы)" });
  const writes = hypotheses.getByRole("checkbox", { name: new RegExp(`${FLOW} записывает в ${DATASET}`) });
  const reads = hypotheses.getByRole("checkbox", { name: new RegExp(`${FLOW} читает из ${SYSTEM}`) });
  await expect(writes).not.toBeChecked();
  await expect(reads).not.toBeChecked();
  await writes.check();
  await panel.getByRole("button", { name: "Сохранить решения" }).click();
  await expect(panel.getByRole("status")).toContainText("Решения сохранены");

  // 3. explicit drafts of both files
  await page.getByRole("checkbox", { name: "Выбрать «flow.md»" }).check();
  await page.getByRole("checkbox", { name: "Выбрать «dataset.md»" }).check();
  await page.getByRole("button", { name: "Проверить выбор (2)" }).click();
  await page.getByRole("button", { name: "Создать черновики (2)" }).click();
  await expect(page.getByText(/Создано черновиков: 2/)).toBeVisible({ timeout: 30_000 });
  const links = page.getByRole("link", { name: /^черновик / });
  // DEF-12: a created draft is linked both in its file row and in the persistent «Результат создания черновиков» block,
  // so count DISTINCT drafts — exactly two drafts were created (no duplicate draft).
  const proposalIds = [
    ...new Set((await links.evaluateAll((els) => els.map((el) => el.getAttribute("href") ?? ""))).map((href) => href.split("/").pop() ?? "")),
  ];
  expect(proposalIds).toHaveLength(2);

  // a draft is not knowledge
  const entityUrl = `/api/entity-graph/entities/${encodeURIComponent(`ent:integration:${FLOW}`)}`;
  expect((await page.request.get(entityUrl, { headers: HEADERS })).status()).toBe(404);

  // 4. the existing governance: ready → MR → merge (double) → sync, for both documents
  for (const id of proposalIds) await approveThroughGitLab(page, request, id);

  // 5. «Предметные сущности»: the chosen relation is verified, with its quote and source revision
  await page.goto(`/graph/entities?entity=${encodeURIComponent(`ent:integration:${FLOW}`)}`);
  const inspector = page.getByRole("region", { name: `Сущность ${FLOW}` });
  await expect(inspector.getByText("Подтверждено")).toBeVisible({ timeout: 15_000 });
  const relation = inspector.getByRole("listitem", { name: new RegExp(`записывает в Датасет E2E ${u}`) });
  await expect(relation.getByText(new RegExp(`${FLOW} writes .model_code. into dataset ${DATASET}`))).toBeVisible();
  await expect(relation.getByRole("link", { name: `Синтетический поток ${u}` })).toBeVisible();
  await expect(page.getByRole("group", { name: /Схема графа: 2 узла, 1 связь/ })).toBeVisible();

  // 6. the document map (Obsidian-like) knows both documents
  await page.goto(`/graph?focus=${encodeURIComponent(`doc:DEMO-E2EFLOW-${u}`)}`);
  await expect(page.getByRole("group", { name: /Схема графа/ })).toBeVisible();
  for (const doc of [`DEMO-E2EFLOW-${u}`, `DEMO-E2EDS-${u}`]) {
    expect((await page.request.get(`/api/documents/${doc}`, { headers: HEADERS })).status()).toBe(200);
  }

  // 7. retrieve the updated relationship; the hypothesis not chosen never became a fact
  const detail = await (await page.request.get(entityUrl, { headers: HEADERS })).json();
  expect(detail.status).toBe("verified");
  expect(detail.relations).toHaveLength(1);
  expect(detail.relations[0].predicate).toBe("writes_to");
  expect(detail.relations[0].evidence[0].document_id).toBe(`DEMO-E2EFLOW-${u}`);
  expect((await page.request.get(`/api/entity-graph/entities/${encodeURIComponent(`ent:system:${SYSTEM}`)}`, { headers: HEADERS })).status()).toBe(404);
});
