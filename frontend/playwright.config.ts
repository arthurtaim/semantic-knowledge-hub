import { defineConfig, devices } from "@playwright/test";

/*
 * Two stacks, no external sites:
 * - "desktop" / "mobile": the offline demo stack (docker compose or `make dev`), E2E_BASE_URL.
 * - "gitlab-mock": started here — loopback TEST DOUBLES of GitLab (:8929), Confluence MCP (:8930) and
 *   Confluence Data Center REST (:8931) from backend/tests/support, a backend in
 *   INTEGRATION_PROFILE=integration_mock (e2e/gitlab-stack.sh) and a Vite dev server proxying to it.
 *   Scenarios tagged @gitlab run there. Passing against doubles is NOT evidence about real systems.
 * - "scripted" / "scripted-mobile" (M5.7, only when E2E_SCRIPTED_URL is set): e2e/m57.spec.ts,
 *   e2e/answerMarkdown.spec.ts (Markdown answers with markers), e2e/answerProvenance.spec.ts (the origin of the
 *   sources as one quiet line, «По происхождению»), e2e/templateStudioAi.spec.ts (Template Studio «Создать с
 *   помощью AI»), e2e/chatHistoryScripted.spec.ts (a Markdown answer restored from the chat history) and
 *   e2e/workAi.spec.ts (M6 «AI план» and `work_inspect` in the chat), e2e/adaptiveRag.spec.ts (the local-first
 *   evidence gate; needs CONFLUENCE_CONNECTOR=mock, skipped otherwise), e2e/workChat.spec.ts (M7 chat work skills)
 *   against a UI whose
 *   backend talks to the SCRIPTED MODEL double (backend/tests/support/scripted_model.py, docs/AI_NATIVE_TOOLS.md
 *   «Scripted model»). The double stands in for a model that chooses tools; it is not evidence about a real model.
 *   Without the variable these specs are not selected at all, so the ordinary suites stay as they are.
 * - "desktop" / "mobile" with E2E_OFFLINE_STACK=1 (M13.1 R6.4): instead of a manually started stand on :5173, a stack
 *   started here with the `make up` defaults (e2e/offline-stack.sh: mock AI, M13 flag off) on :8016 and Vite on :5181
 *   (ports of its own: :8015 / :5179 belong to the dictation stack).
 *   E2E_SHOTS_DIR moves the screenshots of the report specs to a separate folder (e2e/shots.ts).
 * - "m13" / "m13-mobile" (M13-A6, only when E2E_M13=1): e2e/m13.spec.ts and e2e/m13_1.spec.ts (M13.1 R6.4) against
 *   a stack started here — an offline backend with M13_ORCHESTRATION_ENABLED=true over the synthetic M13 corpus
 *   (e2e/m13-stack.sh, mock AI) on :8014 and a Vite dev server on :5178. The mock is not evidence about a real model (live runs: reports/m13/A*, assistant-eval-live).
 * - "m14" / "m14-mobile" (M14.1 TS-10, only when E2E_M14=1): e2e/m14.spec.ts against TWO stacks started here over the
 *   same synthetic corpora as the M14 evaluation plus the M13 corpus and one E2E-only document (mock AI): «on»
 *   (e2e/m14-stack.sh) — M13 + M14 graph evidence + semantic profiles + dictation — on :8017 with Vite on :5182, and
 *   «off» (e2e/m14-off-stack.sh) — every M14 flag off — on :8018 with Vite on :5183. The mock is not evidence about a real model.
 * - "dictation" / "dictation-mobile" (voice dictation, only when E2E_DICTATION=1): e2e/dictation.spec.ts against a stack
 *   started here — an offline backend with STT_ADAPTER=web_speech (e2e/dictation-stack.sh, mock AI) on :8015 and a Vite
 *   dev server on :5179, Russian browser locale. The browser's SpeechRecognition is a scripted fake that returns a fixed
 *   phrase: passing here is NOT evidence about real speech recognition or a real microphone.
 * - "tracker" (M11-A, only when E2E_TRACKER=1): e2e/tracker.spec.ts against a stack started here — an offline backend
 *   with TRACKER_SYNC=fake (e2e/tracker-stack.sh, synthetic «Тестовый трекер A/B», FAKE_ONLY) on :8013 and a Vite
 *   dev server on :5177. Passing here is NOT evidence about any real tracker.
 */
const withGitLabStack = !process.env.E2E_SKIP_GITLAB_STACK;
const withTrackerStack = Boolean(process.env.E2E_TRACKER);
const TRACKER_SPEC = /tracker\.spec\.ts$/;
const withM13Stack = Boolean(process.env.E2E_M13);
const withOfflineStack = Boolean(process.env.E2E_OFFLINE_STACK);
const M13_SPEC = /m13(_1)?\.spec\.ts$/;
const withM14Stack = Boolean(process.env.E2E_M14);
const M14_SPEC = /m14\.spec\.ts$/;
const withDictationStack = Boolean(process.env.E2E_DICTATION);
const DICTATION_SPEC = /dictation\.spec\.ts$/;
const RUSSIAN_BROWSER = { locale: "ru-RU" };
const scriptedUrl = process.env.E2E_SCRIPTED_URL;
const SCRIPTED_SPECS =
  /(m57|answerMarkdown|answerProvenance|templateStudioAi|chatHistoryScripted|workAi|adaptiveRag|workChat|createTask|onboarding)\.spec\.ts$/;

export default defineConfig({
  testDir: "./e2e",
  timeout: 45_000,
  fullyParallel: false,
  workers: 1,
  reporter: [["list"]],
  use: {
    baseURL: process.env.E2E_BASE_URL ?? (withOfflineStack ? "http://127.0.0.1:5181" : "http://127.0.0.1:5173"),
    trace: "retain-on-failure",
  },
  webServer: [
    ...(withOfflineStack
      ? [
          {
            command: "sh e2e/offline-stack.sh",
            url: "http://127.0.0.1:8016/api/health",
            reuseExistingServer: false,
            timeout: 90_000,
          },
          {
            command: "npx vite",
            env: { SKH_BACKEND_URL: "http://127.0.0.1:8016", FRONTEND_PORT: "5181" },
            url: "http://127.0.0.1:5181",
            reuseExistingServer: false,
            timeout: 60_000,
          },
        ]
      : []),
    ...(withDictationStack
      ? [
          {
            command: "sh e2e/dictation-stack.sh",
            url: "http://127.0.0.1:8015/api/health",
            reuseExistingServer: false,
            timeout: 90_000,
          },
          {
            command: "npx vite",
            env: { SKH_BACKEND_URL: "http://127.0.0.1:8015", FRONTEND_PORT: "5179" },
            url: "http://127.0.0.1:5179",
            reuseExistingServer: false,
            timeout: 60_000,
          },
        ]
      : []),
    ...(withM13Stack
      ? [
          {
            command: "sh e2e/m13-stack.sh",
            url: "http://127.0.0.1:8014/api/health",
            reuseExistingServer: false,
            timeout: 90_000,
          },
          {
            command: "npx vite",
            env: { SKH_BACKEND_URL: "http://127.0.0.1:8014", FRONTEND_PORT: "5178" },
            url: "http://127.0.0.1:5178",
            reuseExistingServer: false,
            timeout: 60_000,
          },
        ]
      : []),
    ...(withM14Stack
      ? [
          {
            command: "sh e2e/m14-stack.sh",
            url: "http://127.0.0.1:8017/api/health",
            reuseExistingServer: false,
            timeout: 120_000,
          },
          {
            command: "npx vite",
            env: { SKH_BACKEND_URL: "http://127.0.0.1:8017", FRONTEND_PORT: "5182" },
            url: "http://127.0.0.1:5182",
            reuseExistingServer: false,
            timeout: 60_000,
          },
          {
            command: "sh e2e/m14-off-stack.sh",
            url: "http://127.0.0.1:8018/api/health",
            reuseExistingServer: false,
            timeout: 120_000,
          },
          {
            command: "npx vite",
            env: { SKH_BACKEND_URL: "http://127.0.0.1:8018", FRONTEND_PORT: "5183" },
            url: "http://127.0.0.1:5183",
            reuseExistingServer: false,
            timeout: 60_000,
          },
        ]
      : []),
    ...(withTrackerStack
      ? [
          {
            command: "sh e2e/tracker-stack.sh",
            url: "http://127.0.0.1:8013/api/health",
            reuseExistingServer: false,
            timeout: 90_000,
          },
          {
            command: "npx vite",
            env: { SKH_BACKEND_URL: "http://127.0.0.1:8013", FRONTEND_PORT: "5177" },
            url: "http://127.0.0.1:5177",
            reuseExistingServer: false,
            timeout: 60_000,
          },
        ]
      : []),
    ...(withGitLabStack
    ? [
        {
          command: "cd ../backend && ../.venv/bin/python -m tests.support.gitlab_mock --port 8929",
          url: "http://127.0.0.1:8929/__mock__/state",
          reuseExistingServer: false,
          timeout: 30_000,
        },
        {
          command: "cd ../backend && ../.venv/bin/python -m tests.support.mcp_mock --port 8930",
          url: "http://127.0.0.1:8930/__mock__/state",
          reuseExistingServer: false,
          timeout: 30_000,
        },
        {
          command:
            "cd ../backend && ../.venv/bin/python -m tests.support.confluence_mock --port 8931 --public-url http://127.0.0.1:8931/confluence",
          url: "http://127.0.0.1:8931/__mock__/state",
          reuseExistingServer: false,
          timeout: 30_000,
        },
        {
          command: "sh e2e/gitlab-stack.sh",
          url: "http://127.0.0.1:8011/api/health",
          reuseExistingServer: false,
          timeout: 60_000,
        },
        {
          command: "npx vite",
          env: { SKH_BACKEND_URL: "http://127.0.0.1:8011", FRONTEND_PORT: "5175" },
          url: "http://127.0.0.1:5175",
          reuseExistingServer: false,
          timeout: 60_000,
        },
      ]
    : []),
  ],
  projects: [
    {
      name: "desktop",
      use: { ...devices["Desktop Chrome"], viewport: { width: 1360, height: 900 } },
      grepInvert: /@mobile|@gitlab/,
      testIgnore: [SCRIPTED_SPECS, TRACKER_SPEC, M13_SPEC, M14_SPEC, DICTATION_SPEC],
    },
    { name: "mobile", use: { ...devices["Pixel 7"] }, grep: /@mobile/, testIgnore: [SCRIPTED_SPECS, TRACKER_SPEC, M13_SPEC, M14_SPEC, DICTATION_SPEC] },
    {
      name: "gitlab-mock",
      use: {
        ...devices["Desktop Chrome"],
        viewport: { width: 1360, height: 900 },
        baseURL: "http://127.0.0.1:5175",
      },
      grep: /@gitlab(?!-mobile)/,
      testIgnore: [SCRIPTED_SPECS, TRACKER_SPEC, M13_SPEC, M14_SPEC, DICTATION_SPEC],
    },
    {
      name: "gitlab-mock-mobile",
      use: { ...devices["Pixel 7"], baseURL: "http://127.0.0.1:5175" },
      grep: /@gitlab-mobile/,
      testIgnore: [SCRIPTED_SPECS, TRACKER_SPEC, M13_SPEC, M14_SPEC, DICTATION_SPEC],
    },
    ...(withDictationStack
      ? [
          {
            name: "dictation",
            use: { ...devices["Desktop Chrome"], viewport: { width: 1360, height: 900 }, baseURL: "http://127.0.0.1:5179", ...RUSSIAN_BROWSER },
            testMatch: DICTATION_SPEC,
            grepInvert: /@mobile/,
          },
          {
            name: "dictation-mobile",
            use: { ...devices["Desktop Chrome"], viewport: { width: 390, height: 844 }, hasTouch: true, baseURL: "http://127.0.0.1:5179", ...RUSSIAN_BROWSER },
            testMatch: DICTATION_SPEC,
            grep: /@mobile/,
          },
        ]
      : []),
    ...(withM13Stack
      ? [
          {
            name: "m13",
            use: { ...devices["Desktop Chrome"], viewport: { width: 1360, height: 900 }, baseURL: "http://127.0.0.1:5178" },
            testMatch: M13_SPEC,
            grepInvert: /@mobile/,
          },
          {
            name: "m13-mobile",
            use: { ...devices["Desktop Chrome"], viewport: { width: 390, height: 844 }, hasTouch: true, baseURL: "http://127.0.0.1:5178" },
            testMatch: M13_SPEC,
            grep: /@mobile/,
          },
        ]
      : []),
    ...(withM14Stack
      ? [
          {
            name: "m14",
            use: { ...devices["Desktop Chrome"], viewport: { width: 1360, height: 900 }, baseURL: "http://127.0.0.1:5182" },
            testMatch: M14_SPEC,
            grepInvert: /@mobile/,
          },
          {
            name: "m14-mobile",
            use: { ...devices["Desktop Chrome"], viewport: { width: 390, height: 844 }, hasTouch: true, baseURL: "http://127.0.0.1:5182" },
            testMatch: M14_SPEC,
            grep: /@mobile/,
          },
        ]
      : []),
    ...(withTrackerStack
      ? [
          {
            name: "tracker",
            use: {
              ...devices["Desktop Chrome"],
              viewport: { width: 1360, height: 900 },
              baseURL: "http://127.0.0.1:5177",
            },
            testMatch: TRACKER_SPEC,
          },
        ]
      : []),
    ...(scriptedUrl
      ? [
          {
            name: "scripted",
            use: { ...devices["Desktop Chrome"], viewport: { width: 1360, height: 900 }, baseURL: scriptedUrl },
            testMatch: SCRIPTED_SPECS,
            grepInvert: /@mobile/,
          },
          {
            name: "scripted-mobile",
            use: { ...devices["Pixel 7"], baseURL: scriptedUrl },
            testMatch: SCRIPTED_SPECS,
            grep: /@mobile/,
          },
        ]
      : []),
  ],
});
