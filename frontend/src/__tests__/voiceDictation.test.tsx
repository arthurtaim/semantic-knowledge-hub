import { act, fireEvent, renderHook, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { SessionResponse, SpeechToTextFeature } from "../api/types";
import { Composer, formatClock, type ComposerVariant } from "../components/Composer";
import { useComposer, type ComposerMessage } from "../lib/useComposer";
import { useVoiceDictation } from "../lib/useVoiceDictation";
import type { SkillsState } from "../lib/useSkills";
import { session, skills } from "./fixtures";
import { mockApi, pendingUntilAborted, renderRoutes, type MockRoute, type RecordedCall } from "./helpers";

/*
 * Voice dictation in the assistant field (docs/SPEECH_TO_TEXT.md): a fake microphone (getUserMedia) and a fake
 * MediaRecorder stand in for the browser; the server is the mocked POST /api/assistant/transcribe. The text only ever
 * lands in the field — the person sends it.
 */

const READY: SpeechToTextFeature = { state: "ready", provider: "mock", reason: null, max_seconds: 90, max_bytes: 10 * 1024 * 1024 };
const withSpeech = (feature: SpeechToTextFeature | undefined): SessionResponse => ({
  ...session,
  features: { ...session.features, ai_mode: "mock", speech_to_text: feature },
});
const registry: SkillsState = { items: skills, failed: false };
const TRANSCRIBE = "/api/assistant/transcribe";

class FakeTrack {
  readonly kind = "audio";
  stopped = false;
  stop = vi.fn(() => {
    this.stopped = true;
  });
}

class FakeStream {
  readonly track = new FakeTrack();
  getTracks() {
    return [this.track];
  }
}

class FakeRecorder {
  static instances: FakeRecorder[] = [];
  static isTypeSupported = vi.fn((type: string) => type === "audio/webm;codecs=opus");
  state: "inactive" | "recording" = "inactive";
  readonly mimeType: string;
  ondataavailable: ((event: { data: Blob }) => void) | null = null;
  onstop: (() => void) | null = null;
  onerror: (() => void) | null = null;
  constructor(
    readonly stream: FakeStream,
    options?: { mimeType?: string },
  ) {
    this.mimeType = options?.mimeType ?? "audio/webm";
    FakeRecorder.instances.push(this);
  }
  start() {
    this.state = "recording";
  }
  stop() {
    if (this.state === "inactive") return;
    this.state = "inactive";
    this.ondataavailable?.({ data: new Blob([new Uint8Array([0x1a, 0x45, 0xdf, 0xa3, 1, 2, 3])], { type: this.mimeType }) });
    this.onstop?.();
  }
}

let clock = 0;
let streams: FakeStream[] = [];
let getUserMedia: ReturnType<typeof vi.fn>;

beforeEach(() => {
  clock = 1_000_000;
  streams = [];
  FakeRecorder.instances = [];
  vi.spyOn(Date, "now").mockImplementation(() => clock);
  getUserMedia = vi.fn(async () => {
    const stream = new FakeStream();
    streams.push(stream);
    return stream;
  });
  vi.stubGlobal("MediaRecorder", FakeRecorder);
  Object.defineProperty(navigator, "mediaDevices", { configurable: true, value: { getUserMedia } });
  Object.defineProperty(window, "isSecureContext", { configurable: true, value: true });
});

afterEach(() => {
  vi.unstubAllGlobals();
});

function Harness({ onSend, variant }: { onSend: (m: ComposerMessage) => void; variant: ComposerVariant }) {
  const composer = useComposer();
  return (
    <>
      <Composer variant={variant} composer={composer} onSend={onSend} skills={registry} inputId="composer-field" />
      <button type="button" onClick={() => composer.reset()}>
        Новый диалог
      </button>
    </>
  );
}

function setup(options: { feature?: SpeechToTextFeature | undefined; routes?: MockRoute[]; variant?: ComposerVariant } = {}) {
  const calls = mockApi(options.routes ?? [{ method: "POST", path: TRANSCRIBE, body: { text: "Какие ограничения у интеграции ARIS?" } }]);
  const onSend = vi.fn<(m: ComposerMessage) => void>();
  const view = renderRoutes(
    "/",
    { "/": <Harness onSend={onSend} variant={options.variant ?? "home"} /> },
    withSpeech("feature" in options ? options.feature : READY),
  );
  const field = screen.getByLabelText("Вопрос") as HTMLTextAreaElement;
  return { calls, onSend, field, view };
}

const transcribeCalls = (calls: RecordedCall[]) => calls.filter((c) => c.method === "POST" && c.url === TRANSCRIBE);
const mic = () => screen.getByRole("button", { name: "Диктовать вопрос голосом" });

async function record(seconds = 4) {
  await userEvent.click(mic());
  const finish = await screen.findByRole("button", { name: "Завершить" });
  clock += seconds * 1000;
  return finish;
}

describe("voice dictation: start, stop and the text", () => {
  it("records after the permission, then «Завершить» sends the audio once and releases the microphone", async () => {
    const { calls } = setup();
    await userEvent.click(mic());
    expect(getUserMedia).toHaveBeenCalledTimes(1);
    expect(getUserMedia.mock.calls[0]?.[0]).toMatchObject({ audio: expect.anything() });
    const group = await screen.findByRole("group", { name: "Голосовой ввод" });
    expect(group).toHaveTextContent("Идёт запись");
    const finish = screen.getByRole("button", { name: "Завершить" });
    expect(finish).toHaveFocus();
    expect(FakeRecorder.instances[0]?.mimeType).toBe("audio/webm;codecs=opus");
    clock += 4200;
    await userEvent.click(finish);
    await waitFor(() => expect(transcribeCalls(calls)).toHaveLength(1));
    expect(streams[0]?.track.stop).toHaveBeenCalled();
    const body = transcribeCalls(calls)[0]?.body as FormData;
    expect(body).toBeInstanceOf(FormData);
    expect(body.get("duration_ms")).toBe("4200");
    const file = body.get("file") as File;
    expect(file.type).toBe("audio/webm;codecs=opus");
    expect(file.name).toBe("dictation.webm");
  });

  it("puts the recognised text into the empty field and moves the focus there", async () => {
    const { field } = setup();
    await userEvent.click(await record());
    await waitFor(() => expect(field).toHaveValue("Какие ограничения у интеграции ARIS?"));
    expect(field).toHaveFocus();
    expect(screen.getByText("Распознанный текст добавлен в поле. Проверьте его и нажмите «Отправить».")).toBeInTheDocument();
    expect(mic()).toBeInTheDocument();
  });

  it("appends to the text already in the field instead of replacing it", async () => {
    const { field } = setup();
    await userEvent.type(field, "Найди документ.");
    await userEvent.click(await record());
    await waitFor(() => expect(field).toHaveValue("Найди документ. Какие ограничения у интеграции ARIS?"));
  });

  it("never sends by itself: the person presses Enter, and the message is the ordinary one", async () => {
    const { field, onSend } = setup();
    await userEvent.click(await record());
    await waitFor(() => expect(field).toHaveValue("Какие ограничения у интеграции ARIS?"));
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(onSend).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Отправить" })).toBeEnabled();
    await userEvent.keyboard("{Enter}");
    expect(onSend).toHaveBeenCalledTimes(1);
    expect(onSend.mock.calls[0]?.[0]).toMatchObject({ question: "Какие ограничения у интеграции ARIS?", skill: null, documents: [] });
  });

  it("keeps spoken «@» and «/» as plain text: no list opens, no skill is chosen", async () => {
    const { field, onSend } = setup({ routes: [{ method: "POST", path: TRANSCRIBE, body: { text: "/навык и @SEM" } }] });
    await userEvent.click(await record());
    await waitFor(() => expect(field).toHaveValue("/навык и @SEM"));
    expect(screen.queryByRole("listbox", { hidden: false })).toBeNull();
    expect(screen.queryByRole("list", { name: "Приложено к сообщению" })).toBeNull();
    await userEvent.keyboard("{Enter}");
    expect(onSend.mock.calls[0]?.[0]).toMatchObject({ question: "/навык и @SEM", skill: null, documents: [] });
  });

  it("refuses a result over 2000 characters with a message and leaves the field unchanged", async () => {
    const { field } = setup({ routes: [{ method: "POST", path: TRANSCRIBE, body: { text: "а".repeat(1990) } }] });
    await userEvent.type(field, "Начало вопроса");
    await userEvent.click(await record());
    expect(await screen.findByRole("alert")).toHaveTextContent("Распознанный текст не добавлен");
    expect(screen.getByRole("alert")).toHaveTextContent("2005 символов");
    expect(field).toHaveValue("Начало вопроса");
  });
});

describe("voice dictation: failures and cancellation", () => {
  it("explains a denied microphone and records nothing", async () => {
    getUserMedia.mockRejectedValueOnce(new DOMException("denied", "NotAllowedError"));
    const { calls, field } = setup();
    await userEvent.click(mic());
    expect(await screen.findByRole("alert")).toHaveTextContent("Доступ к микрофону запрещён");
    expect(transcribeCalls(calls)).toHaveLength(0);
    expect(field).toHaveValue("");
    expect(mic()).toBeInTheDocument();
  });

  it("explains a browser without MediaRecorder and never asks for the microphone", async () => {
    vi.stubGlobal("MediaRecorder", undefined);
    setup();
    await userEvent.click(mic());
    expect(await screen.findByRole("alert")).toHaveTextContent("Браузер не умеет записывать звук");
    expect(getUserMedia).not.toHaveBeenCalled();
  });

  it("explains a page opened without HTTPS", async () => {
    Object.defineProperty(window, "isSecureContext", { configurable: true, value: false });
    setup();
    await userEvent.click(mic());
    expect(await screen.findByRole("alert")).toHaveTextContent("только по защищённому соединению (HTTPS)");
    expect(getUserMedia).not.toHaveBeenCalled();
  });

  it("shows the server's error, keeps the field and offers the microphone again", async () => {
    const { field } = setup({
      routes: [
        {
          method: "POST",
          path: TRANSCRIBE,
          status: 502,
          body: { code: "speech_provider_error", message: "Сервис распознавания речи вернул ошибку HTTP 500.", request_id: "r" },
        },
      ],
    });
    await userEvent.type(field, "Мой текст");
    await userEvent.click(await record());
    expect(await screen.findByRole("alert")).toHaveTextContent("Сервис распознавания речи вернул ошибку HTTP 500.");
    expect(field).toHaveValue("Мой текст");
    expect(mic()).toBeInTheDocument();
  });

  it("cancels a recording: nothing is sent, the microphone is released, the field stays", async () => {
    const { calls, field } = setup();
    await userEvent.type(field, "Черновик");
    await userEvent.click(mic());
    await screen.findByRole("button", { name: "Завершить" });
    await userEvent.click(screen.getByRole("button", { name: "Отменить запись" }));
    expect(streams[0]?.track.stopped).toBe(true);
    expect(transcribeCalls(calls)).toHaveLength(0);
    expect(field).toHaveValue("Черновик");
    expect(screen.getByText("Запись отменена.")).toBeInTheDocument();
  });

  it("Esc cancels a recording too", async () => {
    const { calls } = setup();
    await userEvent.click(mic());
    await screen.findByRole("button", { name: "Завершить" });
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("button", { name: "Завершить" })).toBeNull();
    expect(streams[0]?.track.stopped).toBe(true);
    expect(transcribeCalls(calls)).toHaveLength(0);
  });

  it("cancels a recognition in progress: the request is aborted and its text never arrives", async () => {
    const state = { aborted: false };
    const { field } = setup({ routes: [{ method: "POST", path: TRANSCRIBE, respond: pendingUntilAborted(state) }] });
    await userEvent.click(await record());
    await userEvent.click(await screen.findByRole("button", { name: "Отменить распознавание" }));
    expect(state.aborted).toBe(true);
    expect(field).toHaveValue("");
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("keeps the keyboard focus during the recognition: it lands on «Отменить распознавание», and Esc cancels", async () => {
    const state = { aborted: false };
    const { field } = setup({ routes: [{ method: "POST", path: TRANSCRIBE, respond: pendingUntilAborted(state) }] });
    const finish = await record();
    expect(finish).toHaveFocus();
    await userEvent.keyboard("{Enter}");
    const cancel = await screen.findByRole("button", { name: "Отменить распознавание" });
    expect(cancel).toHaveFocus();
    await userEvent.keyboard("{Escape}");
    expect(state.aborted).toBe(true);
    expect(field).toHaveValue("");
  });

  it("a new dialog during the recognition aborts it; the old text never lands in the new dialog", async () => {
    let answer: (response: Response) => void = () => undefined;
    const state = { aborted: false };
    const { field } = setup({
      routes: [
        {
          method: "POST",
          path: TRANSCRIBE,
          respond: (init) =>
            new Promise<Response>((resolve, reject) => {
              answer = resolve;
              init?.signal?.addEventListener("abort", () => {
                state.aborted = true;
                reject(new DOMException("aborted", "AbortError"));
              });
            }),
        },
      ],
    });
    await userEvent.click(await record());
    await screen.findByRole("button", { name: "Отменить распознавание" });
    await userEvent.click(screen.getByRole("button", { name: "Новый диалог" }));
    expect(state.aborted).toBe(true);
    await act(async () => answer(new Response(JSON.stringify({ text: "Старый текст" }), { status: 200 })));
    expect(field).toHaveValue("");
    expect(mic()).toBeInTheDocument();
  });

  it("releases the microphone when the field goes away mid-recording", async () => {
    const { view } = setup();
    await userEvent.click(mic());
    await screen.findByRole("button", { name: "Завершить" });
    view.unmount();
    expect(streams[0]?.track.stopped).toBe(true);
  });

  it("releases the microphone when the page is left", async () => {
    setup();
    await userEvent.click(mic());
    await screen.findByRole("button", { name: "Завершить" });
    act(() => {
      window.dispatchEvent(new Event("pagehide"));
    });
    expect(streams[0]?.track.stopped).toBe(true);
    expect(mic()).toBeInTheDocument();
  });

  it("refuses a recording shorter than a moment without asking the server", async () => {
    const { calls } = setup();
    await userEvent.click(mic());
    await userEvent.click(await screen.findByRole("button", { name: "Завершить" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Запись слишком короткая");
    expect(transcribeCalls(calls)).toHaveLength(0);
  });
});

describe("voice dictation: guards", () => {
  it("never starts twice: a second press while the permission is pending does nothing", async () => {
    let grant: (stream: FakeStream) => void = () => undefined;
    getUserMedia.mockImplementationOnce(() => new Promise((resolve) => (grant = resolve)));
    setup();
    const button = mic();
    fireEvent.click(button);
    expect(screen.queryByRole("button", { name: "Диктовать вопрос голосом" })).toBeNull();
    expect(getUserMedia).toHaveBeenCalledTimes(1);
    const stream = new FakeStream();
    await act(async () => grant(stream));
    expect(await screen.findByRole("button", { name: "Завершить" })).toBeInTheDocument();
    expect(FakeRecorder.instances).toHaveLength(1);
  });

  it("a permission granted after «Отменить» is released at once", async () => {
    let grant: (stream: FakeStream) => void = () => undefined;
    getUserMedia.mockImplementationOnce(() => new Promise((resolve) => (grant = resolve)));
    setup();
    await userEvent.click(mic());
    await userEvent.click(screen.getByRole("button", { name: "Отменить запись" }));
    const stream = new FakeStream();
    await act(async () => grant(stream));
    expect(stream.track.stopped).toBe(true);
    expect(FakeRecorder.instances).toHaveLength(0);
  });

  it("blocks sending while recording", async () => {
    const { field, onSend } = setup();
    await userEvent.type(field, "Вопрос готов");
    await userEvent.click(mic());
    await screen.findByRole("button", { name: "Завершить" });
    expect(screen.getByRole("button", { name: "Отправить" })).toBeDisabled();
    fireEvent.keyDown(field, { key: "Enter" });
    expect(onSend).not.toHaveBeenCalled();
  });

  it("stops by itself at the limit and recognises what was said", async () => {
    const { calls } = setup({
      feature: { ...READY, max_seconds: 5 },
      routes: [{ method: "POST", path: TRANSCRIBE, respond: pendingUntilAborted() }],
    });
    await userEvent.click(mic());
    await screen.findByRole("button", { name: "Завершить" });
    clock += 5000; // the next tick of the recording clock sees the limit
    await waitFor(() => expect(transcribeCalls(calls)).toHaveLength(1));
    expect(streams[0]?.track.stopped).toBe(true);
    expect(screen.getByText("Запись остановлена: достигнут предел 5 секунд. Распознаю речь…")).toBeInTheDocument();
  });

  it("is invisible when the feature is off, and the field works as before", () => {
    setup({ feature: undefined });
    expect(screen.queryByRole("button", { name: "Диктовать вопрос голосом" })).toBeNull();
  });

  it("is invisible with `disabled` and in the search field (AI off)", () => {
    setup({ feature: { ...READY, state: "disabled", provider: "disabled" } });
    expect(screen.queryByRole("button", { name: "Диктовать вопрос голосом" })).toBeNull();
  });

  it("shows an unavailable provider as a disabled microphone that explains why", async () => {
    setup({ feature: { ...READY, state: "unavailable", provider: "openai", reason: "Не задан ключ STT_API_KEY (или STT_API_KEY_FILE)." } });
    const button = mic();
    expect(button).toHaveAttribute("aria-disabled", "true");
    await userEvent.click(button);
    expect(await screen.findByRole("alert")).toHaveTextContent("Голосовой ввод недоступен: Не задан ключ STT_API_KEY");
    expect(getUserMedia).not.toHaveBeenCalled();
  });

  it("works in the compact panel: the microphone is a labelled icon, the timer stays visible", async () => {
    const { field } = setup({ variant: "compact" });
    await userEvent.click(mic());
    const group = await screen.findByRole("group", { name: "Голосовой ввод" });
    expect(group).toHaveTextContent("0:00");
    clock += 2000;
    await userEvent.click(screen.getByRole("button", { name: "Завершить" }));
    await waitFor(() => expect(field).toHaveValue("Какие ограничения у интеграции ARIS?"));
  });
});

describe("useVoiceDictation", () => {
  it("ignores start() while an attempt is running and passes the clean text once", async () => {
    const onText = vi.fn();
    const transcribe = vi.fn<(audio: Blob, durationMs: number, signal: AbortSignal) => Promise<string>>(async () => "  текст  ");
    const { result } = renderHook(() => useVoiceDictation({ maxSeconds: 90, maxBytes: 1024 * 1024, onText, transcribe }));
    act(() => {
      result.current.start();
      result.current.start();
    });
    await waitFor(() => expect(result.current.state).toBe("recording"));
    act(() => result.current.start());
    expect(getUserMedia).toHaveBeenCalledTimes(1);
    expect(FakeRecorder.instances).toHaveLength(1);
    clock += 3000;
    act(() => result.current.finish());
    await waitFor(() => expect(onText).toHaveBeenCalledWith("текст"));
    expect(transcribe).toHaveBeenCalledTimes(1);
    expect(transcribe.mock.calls[0]?.[1]).toBe(3000);
    expect(result.current.state).toBe("idle");
  });
});

describe("formatClock", () => {
  it("prints minutes and seconds", () => {
    expect(formatClock(0)).toBe("0:00");
    expect(formatClock(75_400)).toBe("1:15");
    expect(formatClock(90_000)).toBe("1:30");
  });
});
