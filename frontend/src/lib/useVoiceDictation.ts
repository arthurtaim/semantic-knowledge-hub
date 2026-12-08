import { useCallback, useEffect, useRef, useState } from "react";
import { dictationLanguage, SpeechInputError, type SpeechAdapter, type SpeechAdapterId, type SpeechErrorCode, type SpeechSession } from "./speechInput";
import { webSpeechAdapter } from "./webSpeech";

/*
 * Voice dictation for the assistant field (docs/SPEECH_TO_TEXT.md): the configured STT adapter (speechInput.ts)
 * listens in the browser → the final text goes to `onText` (the composer inserts it into the field; the person edits
 * and sends it — nothing is sent automatically). The application's server never receives audio or text.
 *
 * States: idle → requesting (permission) → recording → transcribing (the browser finishes its last phrase) → idle |
 * error. One attempt at a time; a newer attempt, `cancel`, a changed `resetKey` (another dialog), unmount or leaving
 * the page orphan everything pending of the old one: the browser session is aborted (the microphone is released at
 * once) and a late result is never inserted.
 */

/**
 * STT_ADAPTER → implementation. The ONE place to switch: the corporate Chromium browser (`sber_browser`) uses the
 * browser's Web Speech API like Chrome until a recogniser of its own replaces this entry — Composer does not change.
 */
export const SPEECH_ADAPTERS: Record<SpeechAdapterId, SpeechAdapter> = {
  web_speech: webSpeechAdapter,
  sber_browser: webSpeechAdapter,
};

export type DictationState = "idle" | "requesting" | "recording" | "transcribing" | "error";

export const MAX_DICTATION_SECONDS = 90;
/** After «Завершить» the browser delivers its last phrase; a session that never ends is given up after this. */
export const FINISH_TIMEOUT_MS = 15_000;
const TICK_MS = 250;

const MESSAGES: Record<SpeechErrorCode, string> = {
  unsupported: "Браузер не умеет распознавать речь. Откройте приложение в актуальном Google Chrome.",
  local_unavailable:
    "Браузер не может распознать речь на этом устройстве, а облачное распознавание не разрешено настройками приложения.",
  local_preparing: "Браузер загружает языковой пакет для распознавания речи на устройстве. Попробуйте ещё раз через минуту.",
  not_allowed: "Доступ к микрофону запрещён. Разрешите его для этого сайта в настройках браузера и попробуйте снова.",
  no_microphone: "Микрофон не найден или занят другим приложением.",
  network: "Нет связи со службой распознавания речи браузера. Попробуйте ещё раз.",
  service_blocked: "Браузер запретил распознавание речи: служба распознавания отключена в его настройках.",
  language: "Браузер не распознаёт речь на этом языке.",
  aborted: "Распознавание прервано.",
  failed: "Не удалось распознать речь. Попробуйте ещё раз.",
};

export interface VoiceDictationOptions {
  /** null = no dictation configured. */
  adapter: SpeechAdapter | null;
  /** STT_ALLOW_CLOUD: the browser's cloud recognition is allowed when it cannot recognise on the device. */
  allowCloud: boolean;
  /** The recognised text (trimmed, never empty); called once per successful dictation. */
  onText: (text: string) => void;
  /** Changing it (another dialog) cancels a dictation in progress. */
  resetKey?: unknown;
}

export interface VoiceDictation {
  state: DictationState;
  /** Whole seconds recorded so far (updates once a second). */
  elapsedMs: number;
  error: string | null;
  /** A short sentence for a polite live region («Идёт запись…», «Распознаю речь…», «Запись отменена.»). */
  notice: string;
  start: () => void;
  /** Stop listening; the browser returns the text. */
  finish: () => void;
  /** Drop the dictation; the field stays as it is. */
  cancel: () => void;
  dismissError: () => void;
}

/** Zero-width characters and bidi marks, embeddings and isolates: invisible, yet they can reorder what the person reads. */
const INVISIBLE = /[\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]/g;

/** The recognised text as one plain line: control characters (line breaks included) and invisible marks become spaces. */
export function plainLine(text: string): string {
  let line = "";
  for (const char of text) {
    const code = char.codePointAt(0) ?? 0;
    line += code < 0x20 || (code >= 0x7f && code <= 0x9f) ? " " : char;
  }
  return line.replace(INVISIBLE, " ").replace(/\s+/g, " ").trim();
}

function messageOf(error: unknown): string {
  return MESSAGES[error instanceof SpeechInputError ? error.code : "failed"];
}

export function useVoiceDictation(options: VoiceDictationOptions): VoiceDictation {
  const [state, setStateValue] = useState<DictationState>("idle");
  const [elapsedMs, setElapsed] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState("");
  const latest = useRef(options);
  latest.current = options;
  const stateRef = useRef<DictationState>("idle");
  const attemptRef = useRef(0); // bumping it orphans every callback of the previous attempt
  const sessionRef = useRef<SpeechSession | null>(null);
  const clockRef = useRef<number | null>(null);
  const finishTimerRef = useRef<number | null>(null);

  const setState = useCallback((next: DictationState) => {
    stateRef.current = next;
    setStateValue(next);
  }, []);

  /** Ends the attempt: no callback of it acts any more; the clock and the finish timer stop. */
  const close = useCallback(() => {
    attemptRef.current += 1;
    sessionRef.current = null;
    if (clockRef.current !== null) window.clearInterval(clockRef.current);
    if (finishTimerRef.current !== null) window.clearTimeout(finishTimerRef.current);
    clockRef.current = finishTimerRef.current = null;
  }, []);

  const fail = useCallback(
    (message: string) => {
      close();
      setState("error");
      setError(message);
      setElapsed(0);
    },
    [close, setState],
  );

  const abandon = useCallback(
    (announce: boolean) => {
      const session = sessionRef.current;
      close();
      session?.cancel(); // aborts the browser session: the microphone is released at once
      const was = stateRef.current;
      setError(null); // the old attempt's error does not follow into another dialog
      if (was !== "idle") {
        setState("idle");
        setElapsed(0);
        if (announce && was !== "error") setNotice("Запись отменена.");
      }
    },
    [close, setState],
  );

  const cancel = useCallback(() => abandon(true), [abandon]);

  const stop = useCallback(
    (atLimit: boolean) => {
      const session = sessionRef.current;
      if (stateRef.current !== "recording" || !session) return;
      if (clockRef.current !== null) window.clearInterval(clockRef.current);
      clockRef.current = null;
      setState("transcribing");
      setNotice(
        atLimit ? `Запись остановлена: достигнут предел ${MAX_DICTATION_SECONDS} секунд. Распознаю речь…` : "Распознаю речь…",
      );
      const attempt = attemptRef.current;
      finishTimerRef.current = window.setTimeout(() => {
        if (attempt !== attemptRef.current) return;
        session.cancel();
        fail("Браузер не вернул распознанный текст. Попробуйте ещё раз.");
      }, FINISH_TIMEOUT_MS);
      session.finish();
    },
    [fail, setState],
  );

  const finish = useCallback(() => stop(false), [stop]);

  const start = useCallback(() => {
    const current = stateRef.current;
    if (current === "requesting" || current === "recording" || current === "transcribing") return; // no double start
    setError(null);
    const adapter = latest.current.adapter;
    const unsupported = adapter ? adapter.unsupportedReason({ allowCloud: latest.current.allowCloud }) : MESSAGES.unsupported;
    if (!adapter || unsupported) {
      setState("error");
      setError(unsupported);
      return;
    }
    close();
    const attempt = attemptRef.current;
    const session = adapter.start({ lang: dictationLanguage(), allowCloud: latest.current.allowCloud });
    sessionRef.current = session;
    setState("requesting");
    setNotice("Включаю микрофон…");

    session.listening.then(
      () => {
        if (attempt !== attemptRef.current || stateRef.current !== "requesting") return;
        const startedAt = Date.now();
        const limit = MAX_DICTATION_SECONDS;
        setState("recording");
        setElapsed(0);
        setNotice(`Идёт запись. Нажмите «Завершить», когда закончите (не дольше ${limit} секунд).`);
        clockRef.current = window.setInterval(() => {
          const elapsed = Date.now() - startedAt;
          setElapsed(Math.floor(elapsed / 1000) * 1000);
          if (elapsed >= limit * 1000) stop(true);
        }, TICK_MS);
      },
      (err: unknown) => {
        if (attempt === attemptRef.current) fail(messageOf(err));
      },
    );

    // The text arrives after «Завершить» — or earlier, when the browser ends the session by itself (a long pause).
    session.text.then(
      (text) => {
        if (attempt !== attemptRef.current) return;
        const clean = plainLine(text);
        if (!clean) {
          fail("Речь не распознана. Попробуйте ещё раз ближе к микрофону.");
          return;
        }
        close();
        setState("idle");
        setElapsed(0);
        setNotice("");
        latest.current.onText(clean);
      },
      (err: unknown) => {
        if (attempt === attemptRef.current) fail(messageOf(err));
      },
    );
  }, [close, fail, setState, stop]);

  // Another dialog, or the composer leaves the page: nothing of the old attempt survives.
  useEffect(() => () => abandon(false), [options.resetKey, abandon]);

  useEffect(() => {
    const onHide = () => abandon(false);
    window.addEventListener("pagehide", onHide);
    return () => window.removeEventListener("pagehide", onHide);
  }, [abandon]);

  const dismissError = useCallback(() => {
    if (stateRef.current === "error") setState("idle");
    setError(null);
  }, [setState]);

  return { state, elapsedMs, error, notice, start, finish, cancel, dismissError };
}
