import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { vi } from "vitest";
import { dictationLanguage, SpeechInputError, type SpeechSession } from "../lib/speechInput";
import { SPEECH_ADAPTERS } from "../lib/useVoiceDictation";
import { webSpeechAdapter } from "../lib/webSpeech";
import { installFakeSpeech } from "./fakeSpeech";

/*
 * The minimal STT adapter (docs/SPEECH_TO_TEXT.md): the browser's Web Speech API behind the SpeechAdapter contract.
 * On the device whenever the browser can; the browser's cloud service only when the configuration allows it.
 */

beforeEach(() => {
  Object.defineProperty(window, "isSecureContext", { configurable: true, value: true });
});

afterEach(() => {
  vi.unstubAllGlobals();
});

async function codeOf(promise: Promise<unknown>): Promise<string> {
  try {
    await promise;
  } catch (error) {
    if (error instanceof SpeechInputError) return error.code;
    throw error;
  }
  throw new Error("expected a SpeechInputError");
}

/** Lets the adapter's own async steps (the availability check) run. */
const settle = () => new Promise((resolve) => setTimeout(resolve, 0));

describe("dictationLanguage", () => {
  it("is Russian whenever the browser lists Russian at all, English only for an English-only browser", () => {
    expect(dictationLanguage(["ru-RU", "en-US"])).toBe("ru-RU");
    expect(dictationLanguage(["en-US", "ru"])).toBe("ru-RU"); // an English Chrome of a Russian-speaking engineer
    expect(dictationLanguage(["en-GB"])).toBe("en-US");
    expect(dictationLanguage(["de-DE", "EN"])).toBe("en-US");
    expect(dictationLanguage(["de-DE", "fr-FR"])).toBe("ru-RU");
    expect(dictationLanguage([])).toBe("ru-RU");
  });
});

describe("the adapter registry", () => {
  it("has an adapter for every configured id; the corporate browser uses the Web Speech API for now", () => {
    expect(SPEECH_ADAPTERS.web_speech).toBe(webSpeechAdapter);
    expect(SPEECH_ADAPTERS.sber_browser).toBe(webSpeechAdapter);
  });
});

describe("webSpeechAdapter: feature detection", () => {
  it("is supported where the browser has SpeechRecognition, prefixed or not, on a secure page", () => {
    expect(webSpeechAdapter.unsupportedReason({ allowCloud: true })).toMatch(/не умеет распознавать речь/);
    installFakeSpeech({ prefixed: true });
    expect(webSpeechAdapter.unsupportedReason({ allowCloud: false })).toBeNull();
    vi.unstubAllGlobals();
    installFakeSpeech();
    expect(webSpeechAdapter.unsupportedReason({ allowCloud: false })).toBeNull();
  });

  it("without on-device recognition in the browser and without the cloud permission it is unsupported up front", () => {
    installFakeSpeech({ availability: null });
    expect(webSpeechAdapter.unsupportedReason({ allowCloud: false })).toMatch(/на этом устройстве.*облачное распознавание не разрешено/);
    expect(webSpeechAdapter.unsupportedReason({ allowCloud: true })).toBeNull();
    vi.unstubAllGlobals();
    installFakeSpeech({ localAttribute: false });
    expect(webSpeechAdapter.unsupportedReason({ allowCloud: false })).toMatch(/на этом устройстве/);
    expect(webSpeechAdapter.unsupportedReason({ allowCloud: true })).toBeNull();
  });

  it("refuses a page opened without HTTPS (the browser would deny the microphone)", () => {
    installFakeSpeech();
    Object.defineProperty(window, "isSecureContext", { configurable: true, value: false });
    expect(webSpeechAdapter.unsupportedReason({ allowCloud: true })).toMatch(/защищённому соединению \(HTTPS\)/);
  });

  it("never looks at the User-Agent", () => {
    installFakeSpeech();
    const agent = vi.spyOn(navigator, "userAgent", "get");
    webSpeechAdapter.unsupportedReason({ allowCloud: false });
    webSpeechAdapter.start({ lang: "ru-RU", allowCloud: false }).cancel();
    expect(agent).not.toHaveBeenCalled();
  });
});

describe("webSpeechAdapter: on the device first", () => {
  it("recognises on the device when the language pack is there: one continuous session, final results only", async () => {
    const speech = installFakeSpeech({ availability: "available" });
    const session = webSpeechAdapter.start({ lang: "ru-RU", allowCloud: false });
    await settle();
    expect(speech.available).toHaveBeenCalledWith({ langs: ["ru-RU"], processLocally: true });
    const recognition = speech.last();
    expect(recognition).toMatchObject({ lang: "ru-RU", continuous: true, interimResults: false, processLocally: true });
    expect(recognition.start).toHaveBeenCalledTimes(1);
    expect(recognition.processLocallyAtStart).toBe(true); // set before start(): the browser reads it then
    recognition.listen();
    await session.listening;
    recognition.hear("Какие ограничения");
    recognition.guess("у интеграции");
    recognition.hear("у интеграции ARIS?");
    recognition.repeatAll();
    session.finish();
    expect(recognition.stop).toHaveBeenCalledTimes(1);
    recognition.end();
    await expect(session.text).resolves.toBe("Какие ограничения у интеграции ARIS?");
  });

  it("without the language pack and without the cloud permission: nothing starts, the pack is requested", async () => {
    const speech = installFakeSpeech({ availability: "downloadable" });
    const session = webSpeechAdapter.start({ lang: "en-US", allowCloud: false });
    expect(await codeOf(session.listening)).toBe("local_preparing");
    expect(await codeOf(session.text)).toBe("local_preparing");
    expect(speech.install).toHaveBeenCalledWith({ langs: ["en-US"], processLocally: true });
    expect(speech.instances).toHaveLength(0); // no audio goes anywhere
  });

  it("a language pack the browser refused to install is «not on the device» next time, not «loading» forever", async () => {
    const speech = installFakeSpeech({ availability: "downloadable", installs: false });
    expect(await codeOf(webSpeechAdapter.start({ lang: "ru-RU", allowCloud: false }).listening)).toBe("local_preparing");
    await settle(); // install() answered false
    expect(await codeOf(webSpeechAdapter.start({ lang: "ru-RU", allowCloud: false }).listening)).toBe("local_unavailable");
    expect(speech.install).toHaveBeenCalledTimes(2); // asked again: the browser may agree later
    expect(speech.instances).toHaveLength(0);
  });

  it("a browser with the availability check but without the processLocally attribute cannot keep audio on the device", async () => {
    const speech = installFakeSpeech({ availability: "available", localAttribute: false });
    expect(await codeOf(webSpeechAdapter.start({ lang: "ru-RU", allowCloud: false }).listening)).toBe("local_unavailable");
    expect(speech.instances).toHaveLength(0);
  });

  it("a language the device cannot recognise and no cloud permission: refused, nothing starts", async () => {
    const speech = installFakeSpeech({ availability: "unavailable" });
    const session = webSpeechAdapter.start({ lang: "ru-RU", allowCloud: false });
    expect(await codeOf(session.listening)).toBe("local_unavailable");
    expect(speech.install).not.toHaveBeenCalled();
    expect(speech.instances).toHaveLength(0);
  });

  it("a browser without on-device recognition and no cloud permission: refused, nothing starts", async () => {
    const speech = installFakeSpeech({ availability: null });
    expect(await codeOf(webSpeechAdapter.start({ lang: "ru-RU", allowCloud: false }).listening)).toBe("local_unavailable");
    expect(speech.instances).toHaveLength(0);
  });

  it("an availability check that throws counts as «not on the device»", async () => {
    const speech = installFakeSpeech({ availability: "reject" });
    expect(await codeOf(webSpeechAdapter.start({ lang: "ru-RU", allowCloud: false }).listening)).toBe("local_unavailable");
    expect(speech.instances).toHaveLength(0);
  });
});

describe("webSpeechAdapter: the browser's cloud only when allowed", () => {
  it("falls back to the cloud for a language the device lacks — and still asks for the pack for next time", async () => {
    const speech = installFakeSpeech({ availability: "downloadable" });
    const session = webSpeechAdapter.start({ lang: "ru-RU", allowCloud: true });
    await settle();
    expect(speech.install).toHaveBeenCalledWith({ langs: ["ru-RU"], processLocally: true });
    const recognition = speech.last();
    expect(recognition.processLocally).toBe(false);
    recognition.listen();
    await session.listening;
    recognition.hear("Привет");
    session.finish();
    recognition.end();
    await expect(session.text).resolves.toBe("Привет");
  });

  it("uses the cloud in a browser without the on-device extension when allowed", async () => {
    const speech = installFakeSpeech({ availability: null, prefixed: true });
    webSpeechAdapter.start({ lang: "ru-RU", allowCloud: true });
    await settle();
    expect(speech.last().processLocally).toBe(false);
    expect(speech.last().start).toHaveBeenCalledTimes(1);
  });

  it("stays on the device when it can, even with the cloud allowed", async () => {
    const speech = installFakeSpeech({ availability: "available" });
    webSpeechAdapter.start({ lang: "ru-RU", allowCloud: true });
    await settle();
    expect(speech.last().processLocally).toBe(true);
  });
});

describe("webSpeechAdapter: errors, silence and cancel", () => {
  async function started(allowCloud = false): Promise<{ session: SpeechSession; recognition: ReturnType<ReturnType<typeof installFakeSpeech>["last"]> }> {
    const speech = installFakeSpeech();
    const session = webSpeechAdapter.start({ lang: "ru-RU", allowCloud });
    await settle();
    return { session, recognition: speech.last() };
  }

  it.each([
    ["not-allowed", "not_allowed"],
    ["audio-capture", "no_microphone"],
    ["network", "network"],
    ["language-not-supported", "language"],
    ["bad-grammar", "failed"],
    ["something-new", "failed"],
  ])("maps the browser error %s to %s", async (browserCode, code) => {
    const { session, recognition } = await started();
    recognition.fail(browserCode);
    expect(await codeOf(session.listening)).toBe(code);
    expect(await codeOf(session.text)).toBe(code);
  });

  it("an on-device session the browser refuses (the pack vanished) is «not on the device»", async () => {
    const { session, recognition } = await started();
    recognition.fail("service-not-allowed");
    expect(await codeOf(session.text)).toBe("local_unavailable");
  });

  it("an on-device session the browser refuses, with the cloud allowed, is a blocked service — not «cloud not allowed»", async () => {
    const { session, recognition } = await started(true);
    recognition.fail("service-not-allowed");
    expect(await codeOf(session.text)).toBe("service_blocked");
  });

  it("a cloud session the browser refuses is a blocked service", async () => {
    const speech = installFakeSpeech({ availability: "unavailable" });
    const session = webSpeechAdapter.start({ lang: "ru-RU", allowCloud: true });
    await settle();
    speech.last().fail("service-not-allowed");
    expect(await codeOf(session.text)).toBe("service_blocked");
  });

  it("an error after some speech still fails: no half text", async () => {
    const { session, recognition } = await started();
    recognition.listen();
    recognition.hear("Первая половина");
    recognition.fail("network");
    expect(await codeOf(session.text)).toBe("network");
  });

  it("silence is an empty text, not an error", async () => {
    const { session, recognition } = await started();
    recognition.listen();
    recognition.fail("no-speech");
    await expect(session.listening).resolves.toBeUndefined();
    await expect(session.text).resolves.toBe("");
  });

  it("when the browser ends the session by itself, the text heard so far is the result", async () => {
    const { session, recognition } = await started();
    recognition.listen();
    recognition.hear("Сказал и замолчал");
    recognition.end();
    await expect(session.text).resolves.toBe("Сказал и замолчал");
  });

  it("cancel aborts the browser session, drops what was heard and ignores late events", async () => {
    const { session, recognition } = await started();
    recognition.listen();
    recognition.hear("Не нужно");
    session.cancel();
    expect(recognition.abort).toHaveBeenCalledTimes(1);
    expect(recognition.onresult).toBeNull();
    expect(recognition.onend).toBeNull();
    expect(await codeOf(session.text)).toBe("aborted");
  });

  it("cancel during the availability check: no recogniser is ever created", async () => {
    const speech = installFakeSpeech();
    const session = webSpeechAdapter.start({ lang: "ru-RU", allowCloud: false });
    session.cancel();
    await settle();
    expect(speech.instances).toHaveLength(0);
    expect(await codeOf(session.listening)).toBe("aborted");
  });

  it("a recogniser that cannot start is a failure, not a hang", async () => {
    installFakeSpeech({ startThrows: true });
    const session = webSpeechAdapter.start({ lang: "ru-RU", allowCloud: false });
    expect(await codeOf(session.listening)).toBe("failed");
    expect(await codeOf(session.text)).toBe("failed");
  });

  it("a session the browser aborts by itself (not our cancel) is a failure", async () => {
    const { session, recognition } = await started();
    recognition.listen();
    recognition.fail("aborted");
    expect(await codeOf(session.text)).toBe("failed");
  });

  it("in a browser without SpeechRecognition the session fails as unsupported", async () => {
    const session = webSpeechAdapter.start({ lang: "ru-RU", allowCloud: true });
    expect(await codeOf(session.listening)).toBe("unsupported");
  });
});
