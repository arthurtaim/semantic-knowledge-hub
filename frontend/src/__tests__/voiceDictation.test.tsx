import { act, fireEvent, renderHook, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { SessionResponse, SpeechToTextFeature } from "../api/types";
import { Composer, formatClock, type ComposerVariant } from "../components/Composer";
import { useComposer, type ComposerMessage } from "../lib/useComposer";
import { FINISH_TIMEOUT_MS, MAX_DICTATION_SECONDS, useVoiceDictation } from "../lib/useVoiceDictation";
import type { SkillsState } from "../lib/useSkills";
import { webSpeechAdapter } from "../lib/webSpeech";
import { installFakeSpeech, type FakeSpeech } from "./fakeSpeech";
import { session, skills } from "./fixtures";
import { mockApi, renderRoutes, type RecordedCall } from "./helpers";

/*
 * Voice dictation in the assistant field (docs/SPEECH_TO_TEXT.md): a fake Web Speech API (`SpeechRecognition` with
 * the on-device extension) stands in for the browser. Speech never reaches the application's server — the text only
 * ever lands in the field, and the person sends it.
 */

const WEB_SPEECH: SpeechToTextFeature = { adapter: "web_speech", allow_cloud: false };
const PHRASE = "Какие ограничения у интеграции ARIS?";
const withSpeech = (feature: SpeechToTextFeature | undefined): SessionResponse => ({
  ...session,
  features: { ...session.features, ai_mode: "mock", speech_to_text: feature },
});
const registry: SkillsState = { items: skills, failed: false };

let clock = 0;
let speech: FakeSpeech;

function setLanguages(languages: string[]) {
  Object.defineProperty(navigator, "languages", { configurable: true, value: languages });
}

beforeEach(() => {
  clock = 1_000_000;
  vi.spyOn(Date, "now").mockImplementation(() => clock);
  Object.defineProperty(window, "isSecureContext", { configurable: true, value: true });
  setLanguages(["ru-RU", "en-US"]);
  speech = installFakeSpeech();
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

function setup(options: { feature?: SpeechToTextFeature | undefined; variant?: ComposerVariant } = {}) {
  const calls = mockApi([]);
  const onSend = vi.fn<(m: ComposerMessage) => void>();
  const view = renderRoutes(
    "/",
    { "/": <Harness onSend={onSend} variant={options.variant ?? "home"} /> },
    withSpeech("feature" in options ? options.feature : WEB_SPEECH),
  );
  const field = screen.getByLabelText("Вопрос") as HTMLTextAreaElement;
  return { calls, onSend, field, view };
}

const mic = () => screen.getByRole("button", { name: "Диктовать вопрос голосом" });
const writes = (calls: RecordedCall[]) => calls.filter((c) => c.method !== "GET");

/** Presses the microphone and lets the browser grant it: «Идёт запись». */
async function listening() {
  await userEvent.click(mic());
  await waitFor(() => expect(speech.instances).toHaveLength(1));
  // The browser fires `audiostart` on its own; findByRole waits for the recording the way user-event does (the focus
  // moves from the field to «Завершить», and the field's blur updates the composer).
  speech.last().listen();
  return screen.findByRole("button", { name: "Завершить" });
}

/** Says the phrases, presses «Завершить», and the browser ends its session. */
async function dictate(...phrases: string[]) {
  const finish = await listening();
  clock += 4000;
  await act(async () => speech.last().hear(...(phrases.length ? phrases : [PHRASE])));
  await userEvent.click(finish);
  await act(async () => speech.last().end());
}

describe("voice dictation: start, stop and the text", () => {
  it("listens after the permission, «Завершить» stops the browser's recogniser, and the text lands in the field", async () => {
    const { field } = setup();
    await userEvent.click(mic());
    expect(screen.getByRole("group", { name: "Голосовой ввод" })).toHaveTextContent("Разрешите доступ к микрофону…");
    await waitFor(() => expect(speech.instances).toHaveLength(1));
    const recognition = speech.last();
    expect(recognition).toMatchObject({ lang: "ru-RU", continuous: true, interimResults: false, processLocally: true });
    expect(recognition.start).toHaveBeenCalledTimes(1);
    await act(async () => recognition.listen());
    const finish = await screen.findByRole("button", { name: "Завершить" });
    expect(screen.getByRole("group", { name: "Голосовой ввод" })).toHaveTextContent("Идёт запись");
    expect(finish).toHaveFocus();
    clock += 4200;
    await userEvent.click(finish);
    expect(recognition.stop).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("group", { name: "Голосовой ввод" })).toHaveTextContent("Распознаю речь…");
    await act(async () => recognition.hear("Какие ограничения", "у интеграции ARIS?")); // the last results come after stop()
    expect(field).toHaveValue("");
    await act(async () => recognition.end());
    await waitFor(() => expect(field).toHaveValue(PHRASE));
    expect(field).toHaveFocus();
    expect(screen.getByText("Распознанный текст добавлен в поле. Проверьте его и нажмите «Отправить».")).toBeInTheDocument();
    expect(mic()).toBeInTheDocument();
  });

  it("appends to the text already in the field instead of replacing it", async () => {
    const { field } = setup();
    await userEvent.type(field, "Найди документ.");
    await dictate();
    await waitFor(() => expect(field).toHaveValue(`Найди документ. ${PHRASE}`));
  });

  it("never sends by itself and nothing goes to the application's server; Enter sends the ordinary message", async () => {
    const { calls, field, onSend } = setup();
    await dictate();
    await waitFor(() => expect(field).toHaveValue(PHRASE));
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(onSend).not.toHaveBeenCalled();
    expect(writes(calls)).toEqual([]);
    expect(screen.getByRole("button", { name: "Отправить" })).toBeEnabled();
    await userEvent.keyboard("{Enter}");
    expect(onSend).toHaveBeenCalledTimes(1);
    expect(onSend.mock.calls[0]?.[0]).toMatchObject({ question: PHRASE, skill: null, documents: [] });
  });

  it("keeps spoken «@» and «/» as plain text: no list opens, no skill is chosen", async () => {
    const { field, onSend } = setup();
    await dictate("/навык и @SEM");
    await waitFor(() => expect(field).toHaveValue("/навык и @SEM"));
    expect(screen.queryByRole("listbox", { hidden: false })).toBeNull();
    expect(screen.queryByRole("list", { name: "Приложено к сообщению" })).toBeNull();
    await userEvent.keyboard("{Enter}");
    expect(onSend.mock.calls[0]?.[0]).toMatchObject({ question: "/навык и @SEM", skill: null, documents: [] });
  });

  it("refuses a result over 2000 characters with a message and leaves the field unchanged", async () => {
    const { field } = setup();
    await userEvent.type(field, "Начало вопроса");
    await dictate("а".repeat(1990));
    expect(await screen.findByRole("alert")).toHaveTextContent("Распознанный текст не добавлен");
    expect(screen.getByRole("alert")).toHaveTextContent("2005 символов");
    expect(field).toHaveValue("Начало вопроса");
  });

  it("dictates in English when the browser speaks only English", async () => {
    setLanguages(["en-GB"]);
    setup();
    await listening();
    expect(speech.last().lang).toBe("en-US");
    expect(speech.available).toHaveBeenCalledWith({ langs: ["en-US"], processLocally: true });
  });

  it("takes the text when the browser ends the session by itself (a long pause)", async () => {
    const { field } = setup();
    await listening();
    await act(async () => speech.last().hear(PHRASE));
    await act(async () => speech.last().end());
    await waitFor(() => expect(field).toHaveValue(PHRASE));
    expect(mic()).toBeInTheDocument();
  });
});

describe("voice dictation: on the device unless the cloud is allowed", () => {
  it("does not start when the device cannot recognise and the cloud is not allowed", async () => {
    speech = installFakeSpeech({ availability: "unavailable" });
    const { field } = setup();
    await userEvent.click(mic());
    expect(await screen.findByRole("alert")).toHaveTextContent("облачное распознавание не разрешено");
    expect(speech.instances).toHaveLength(0);
    expect(field).toHaveValue("");
    expect(mic()).toBeInTheDocument();
  });

  it("asks to retry while the browser fetches its language pack", async () => {
    speech = installFakeSpeech({ availability: "downloadable" });
    setup();
    await userEvent.click(mic());
    expect(await screen.findByRole("alert")).toHaveTextContent("загружает языковой пакет");
    expect(speech.install).toHaveBeenCalledWith({ langs: ["ru-RU"], processLocally: true });
    expect(speech.instances).toHaveLength(0);
  });

  it("a browser that cannot recognise on the device shows a disabled microphone when the cloud is not allowed", async () => {
    speech = installFakeSpeech({ availability: null });
    setup();
    const button = mic();
    expect(button).toHaveAttribute("aria-disabled", "true");
    expect(button).toHaveAttribute("title", expect.stringContaining("облачное распознавание не разрешено"));
    await userEvent.click(button);
    expect(speech.instances).toHaveLength(0);
  });

  it("uses the browser's cloud only when the configuration allows it", async () => {
    speech = installFakeSpeech({ availability: "unavailable" });
    const { field } = setup({ feature: { adapter: "web_speech", allow_cloud: true } });
    await dictate();
    expect(speech.last().processLocally).toBe(false);
    await waitFor(() => expect(field).toHaveValue(PHRASE));
  });

  it("the corporate browser's adapter works the same way for now", async () => {
    const { field } = setup({ feature: { adapter: "sber_browser", allow_cloud: false } });
    await dictate();
    expect(speech.last().processLocally).toBe(true);
    await waitFor(() => expect(field).toHaveValue(PHRASE));
  });
});

describe("voice dictation: failures and cancellation", () => {
  it("explains a denied microphone and inserts nothing", async () => {
    const { field } = setup();
    await userEvent.click(mic());
    await waitFor(() => expect(speech.instances).toHaveLength(1));
    await act(async () => speech.last().fail("not-allowed"));
    expect(await screen.findByRole("alert")).toHaveTextContent("Доступ к микрофону запрещён");
    expect(field).toHaveValue("");
    expect(mic()).toBeInTheDocument();
  });

  it("a browser without speech recognition shows a disabled microphone that explains why", async () => {
    vi.unstubAllGlobals();
    setup();
    const button = mic();
    expect(button).toHaveAttribute("aria-disabled", "true");
    expect(button).toHaveAttribute("title", expect.stringContaining("Браузер не умеет распознавать речь"));
    await userEvent.click(button);
    expect(await screen.findByRole("alert")).toHaveTextContent("Голосовой ввод недоступен: Браузер не умеет распознавать речь");
  });

  it("explains a page opened without HTTPS and never starts the recogniser", async () => {
    Object.defineProperty(window, "isSecureContext", { configurable: true, value: false });
    setup();
    await userEvent.click(mic());
    expect(await screen.findByRole("alert")).toHaveTextContent("только по защищённому соединению (HTTPS)");
    expect(speech.instances).toHaveLength(0);
  });

  it("a network failure keeps the field and offers the microphone again — no half text", async () => {
    speech = installFakeSpeech({ availability: "unavailable" });
    const { field } = setup({ feature: { adapter: "web_speech", allow_cloud: true } });
    await userEvent.type(field, "Мой текст");
    await listening();
    await act(async () => speech.last().hear("Первая половина"));
    await act(async () => speech.last().fail("network"));
    expect(await screen.findByRole("alert")).toHaveTextContent("Нет связи со службой распознавания речи браузера");
    expect(field).toHaveValue("Мой текст");
    expect(mic()).toBeInTheDocument();
  });

  it("silence is «nothing recognised», and the field stays as it was", async () => {
    const { field } = setup();
    const finish = await listening();
    await userEvent.click(finish);
    await act(async () => speech.last().fail("no-speech"));
    expect(await screen.findByRole("alert")).toHaveTextContent("Речь не распознана");
    expect(field).toHaveValue("");
  });

  it("cancels a recording: the browser session is aborted, the field stays", async () => {
    const { field } = setup();
    await userEvent.type(field, "Черновик");
    await listening();
    await act(async () => speech.last().hear("лишнее"));
    await userEvent.click(screen.getByRole("button", { name: "Отменить запись" }));
    expect(speech.last().abort).toHaveBeenCalledTimes(1);
    expect(field).toHaveValue("Черновик");
    expect(screen.getByText("Запись отменена.")).toBeInTheDocument();
  });

  it("Esc cancels a recording too", async () => {
    setup();
    await listening();
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("button", { name: "Завершить" })).toBeNull();
    expect(speech.last().abort).toHaveBeenCalledTimes(1);
  });

  it("cancels a recognition in progress: its text never arrives", async () => {
    const { field } = setup();
    const finish = await listening();
    await userEvent.click(finish);
    await userEvent.click(await screen.findByRole("button", { name: "Отменить распознавание" }));
    expect(speech.last().abort).toHaveBeenCalledTimes(1);
    expect(field).toHaveValue("");
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("keeps the keyboard focus during the recognition: it lands on «Отменить распознавание», and Esc cancels", async () => {
    const { field } = setup();
    const finish = await listening();
    expect(finish).toHaveFocus();
    await userEvent.keyboard("{Enter}");
    const cancel = await screen.findByRole("button", { name: "Отменить распознавание" });
    expect(cancel).toHaveFocus();
    await userEvent.keyboard("{Escape}");
    expect(speech.last().abort).toHaveBeenCalledTimes(1);
    expect(field).toHaveValue("");
  });

  it("a new dialog during the recognition aborts it; the old text never lands in the new dialog", async () => {
    const { field } = setup();
    const finish = await listening();
    const recognition = speech.last();
    const late = recognition.onresult;
    await userEvent.click(finish);
    await userEvent.click(screen.getByRole("button", { name: "Новый диалог" }));
    expect(recognition.abort).toHaveBeenCalledTimes(1);
    await act(async () => late?.({ resultIndex: 0, results: [Object.assign([{ transcript: "Старый текст", confidence: 1 }], { isFinal: true })] }));
    expect(field).toHaveValue("");
    expect(mic()).toBeInTheDocument();
  });

  it("a new dialog clears the error of the old one", async () => {
    setup();
    await userEvent.click(mic());
    await waitFor(() => expect(speech.instances).toHaveLength(1));
    await act(async () => speech.last().fail("not-allowed"));
    expect(await screen.findByRole("alert")).toHaveTextContent("Доступ к микрофону запрещён");
    await userEvent.click(screen.getByRole("button", { name: "Новый диалог" }));
    expect(screen.queryByText(/Доступ к микрофону запрещён/)).toBeNull();
  });

  it("releases the microphone when the field goes away mid-recording", async () => {
    const { view } = setup();
    await listening();
    view.unmount();
    expect(speech.last().abort).toHaveBeenCalledTimes(1);
  });

  it("releases the microphone when the page is left", async () => {
    setup();
    await listening();
    act(() => {
      window.dispatchEvent(new Event("pagehide"));
    });
    expect(speech.last().abort).toHaveBeenCalledTimes(1);
    expect(mic()).toBeInTheDocument();
  });
});

describe("voice dictation: guards", () => {
  it("never starts twice: a second press while the permission is pending does nothing", async () => {
    setup();
    fireEvent.click(mic());
    expect(screen.queryByRole("button", { name: "Диктовать вопрос голосом" })).toBeNull();
    await waitFor(() => expect(speech.instances).toHaveLength(1));
    await act(async () => speech.last().listen());
    expect(await screen.findByRole("button", { name: "Завершить" })).toBeInTheDocument();
    expect(speech.instances).toHaveLength(1);
  });

  it("a permission granted after «Отменить» starts nothing", async () => {
    setup();
    await userEvent.click(mic());
    await waitFor(() => expect(speech.instances).toHaveLength(1));
    const recognition = speech.last();
    await userEvent.click(screen.getByRole("button", { name: "Отменить запись" }));
    expect(recognition.abort).toHaveBeenCalledTimes(1);
    await act(async () => recognition.listen());
    expect(screen.queryByRole("button", { name: "Завершить" })).toBeNull();
    expect(mic()).toBeInTheDocument();
  });

  it("blocks sending while recording", async () => {
    const { field, onSend } = setup();
    await userEvent.type(field, "Вопрос готов");
    await listening();
    expect(screen.getByRole("button", { name: "Отправить" })).toBeDisabled();
    fireEvent.keyDown(field, { key: "Enter" });
    expect(onSend).not.toHaveBeenCalled();
  });

  it(`stops by itself at the limit (${MAX_DICTATION_SECONDS} s) and recognises what was said`, async () => {
    setup();
    await listening();
    clock += MAX_DICTATION_SECONDS * 1000; // the next tick of the recording clock sees the limit
    await waitFor(() => expect(speech.last().stop).toHaveBeenCalledTimes(1));
    expect(screen.getByText(`Запись остановлена: достигнут предел ${MAX_DICTATION_SECONDS} секунд. Распознаю речь…`)).toBeInTheDocument();
  });

  it("is invisible when the feature is off, and the field works as before", () => {
    setup({ feature: undefined });
    expect(screen.queryByRole("button", { name: "Диктовать вопрос голосом" })).toBeNull();
  });

  it("is invisible with `disabled`", () => {
    setup({ feature: { adapter: "disabled", allow_cloud: false } });
    expect(screen.queryByRole("button", { name: "Диктовать вопрос голосом" })).toBeNull();
  });

  it("is invisible for an adapter this page does not know (a newer server)", () => {
    setup({ feature: { adapter: "salute" as SpeechToTextFeature["adapter"], allow_cloud: false } });
    expect(screen.queryByRole("button", { name: "Диктовать вопрос голосом" })).toBeNull();
  });

  it("works in the compact panel: the microphone is a labelled icon, the timer stays visible", async () => {
    const { field } = setup({ variant: "compact" });
    await listening();
    const group = screen.getByRole("group", { name: "Голосовой ввод" });
    expect(group).toHaveTextContent("0:00");
    clock += 2000;
    await act(async () => speech.last().hear(PHRASE));
    await userEvent.click(screen.getByRole("button", { name: "Завершить" }));
    await act(async () => speech.last().end());
    await waitFor(() => expect(field).toHaveValue(PHRASE));
  });
});

describe("useVoiceDictation", () => {
  it("ignores start() while an attempt is running and passes the clean text once", async () => {
    const onText = vi.fn();
    const { result } = renderHook(() => useVoiceDictation({ adapter: webSpeechAdapter, allowCloud: false, onText }));
    act(() => {
      result.current.start();
      result.current.start();
    });
    await waitFor(() => expect(speech.instances).toHaveLength(1));
    await act(async () => speech.last().listen());
    await waitFor(() => expect(result.current.state).toBe("recording"));
    act(() => result.current.start());
    expect(speech.instances).toHaveLength(1);
    await act(async () => speech.last().hear("  текст  "));
    act(() => result.current.finish());
    expect(result.current.state).toBe("transcribing");
    await act(async () => speech.last().end());
    await waitFor(() => expect(onText).toHaveBeenCalledWith("текст"));
    expect(onText).toHaveBeenCalledTimes(1);
    expect(result.current.state).toBe("idle");
  });

  it("passes one plain line: line breaks, control characters and bidi marks become single spaces", async () => {
    const onText = vi.fn();
    const { result } = renderHook(() => useVoiceDictation({ adapter: webSpeechAdapter, allowCloud: false, onText }));
    act(() => result.current.start());
    await waitFor(() => expect(speech.instances).toHaveLength(1));
    await act(async () => speech.last().listen());
    await act(async () => speech.last().hear("Первая\nстрока\t\u0007 и‮ ARIS‏  "));
    act(() => result.current.finish());
    await act(async () => speech.last().end());
    expect(onText).toHaveBeenCalledWith("Первая строка и ARIS");
  });

  it("an answer of only invisible characters counts as nothing recognised", async () => {
    const onText = vi.fn();
    const { result } = renderHook(() => useVoiceDictation({ adapter: webSpeechAdapter, allowCloud: false, onText }));
    act(() => result.current.start());
    await waitFor(() => expect(speech.instances).toHaveLength(1));
    await act(async () => speech.last().listen());
    await act(async () => speech.last().hear("‎\n⁦"));
    act(() => result.current.finish());
    await act(async () => speech.last().end());
    expect(onText).not.toHaveBeenCalled();
    expect(result.current.error).toMatch(/Речь не распознана/);
  });

  it("gives up when the browser never returns the text after «Завершить»", async () => {
    const onText = vi.fn();
    const { result } = renderHook(() => useVoiceDictation({ adapter: webSpeechAdapter, allowCloud: false, onText }));
    act(() => result.current.start());
    await waitFor(() => expect(speech.instances).toHaveLength(1));
    await act(async () => speech.last().listen());
    await waitFor(() => expect(result.current.state).toBe("recording"));
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "setInterval", "clearInterval"] });
    try {
      act(() => result.current.finish());
      act(() => {
        vi.advanceTimersByTime(FINISH_TIMEOUT_MS - 1);
      });
      expect(result.current.state).toBe("transcribing");
      act(() => {
        vi.advanceTimersByTime(1);
      });
    } finally {
      vi.useRealTimers();
    }
    expect(result.current.state).toBe("error");
    expect(result.current.error).toMatch(/не вернул распознанный текст/);
    expect(speech.last().abort).toHaveBeenCalledTimes(1);
    await act(async () => speech.last().end());
    expect(onText).not.toHaveBeenCalled();
  });
});

describe("formatClock", () => {
  it("prints minutes and seconds", () => {
    expect(formatClock(0)).toBe("0:00");
    expect(formatClock(75_400)).toBe("1:15");
    expect(formatClock(90_000)).toBe("1:30");
  });
});
