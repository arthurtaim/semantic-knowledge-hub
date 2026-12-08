import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, api, isCancelled } from "../api/client";

/*
 * Voice dictation for the assistant field (docs/SPEECH_TO_TEXT.md): getUserMedia → MediaRecorder → one recording →
 * POST /api/assistant/transcribe → the text goes to `onText` (the composer inserts it into the field; the person edits
 * and sends it — nothing is sent automatically). The browser's SpeechRecognition is not used: audio would go to the
 * browser vendor's service, outside the application's configuration.
 *
 * States: idle → requesting (permission) → recording → transcribing → idle | error. One attempt at a time; a newer
 * attempt, `cancel`, a changed `resetKey` (another dialog), unmount or leaving the page orphan everything pending of
 * the old one: the microphone is released at once, the upload is aborted, and a late answer is never inserted.
 */

export type DictationState = "idle" | "requesting" | "recording" | "transcribing" | "error";

/** MediaRecorder types by preference: Opus in WebM (Chrome, Edge, Firefox), AAC in MP4 (Safari), Opus in Ogg. */
export const DICTATION_TYPES = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4", "audio/ogg;codecs=opus"] as const;
export const MIN_RECORDING_MS = 600;
const TICK_MS = 250;
const CHUNK_MS = 1000;
const BITS_PER_SECOND = 64_000;

export interface VoiceDictationOptions {
  maxSeconds: number;
  maxBytes: number;
  /** The recognised text (trimmed, never empty); called once per successful recording. */
  onText: (text: string) => void;
  /** Changing it (another dialog) cancels a recording or a transcription in progress. */
  resetKey?: unknown;
  /** Replaces the server call (tests). */
  transcribe?: (audio: Blob, durationMs: number, signal: AbortSignal) => Promise<string>;
}

export interface VoiceDictation {
  state: DictationState;
  /** Whole seconds recorded so far (updates once a second). */
  elapsedMs: number;
  error: string | null;
  /** A short sentence for a polite live region («Идёт запись…», «Распознаю речь…», «Запись отменена.»). */
  notice: string;
  start: () => void;
  /** Stop recording and send the audio for recognition. */
  finish: () => void;
  /** Discard the recording (or abort the recognition); the field stays as it is. */
  cancel: () => void;
  dismissError: () => void;
}

/** Why dictation cannot work in this browser, or null. */
export function dictationSupport(): string | null {
  if (typeof window !== "undefined" && window.isSecureContext === false) {
    return "Микрофон доступен только по защищённому соединению (HTTPS) или на localhost.";
  }
  if (typeof navigator === "undefined" || !navigator.mediaDevices?.getUserMedia) {
    return "Браузер не даёт доступа к микрофону. Откройте приложение в актуальном Chrome, Edge, Firefox или Safari.";
  }
  if (typeof MediaRecorder === "undefined") {
    return "Браузер не умеет записывать звук (нет MediaRecorder). Откройте приложение в актуальном Chrome, Edge, Firefox или Safari.";
  }
  return null;
}

/** The first recorder type this browser supports; undefined = let the browser choose. */
export function pickRecorderType(): string | undefined {
  if (typeof MediaRecorder === "undefined" || typeof MediaRecorder.isTypeSupported !== "function") return undefined;
  return DICTATION_TYPES.find((type) => MediaRecorder.isTypeSupported(type));
}

export function microphoneError(error: unknown): string {
  const name = error instanceof Error || error instanceof DOMException ? error.name : "";
  switch (name) {
    case "NotAllowedError":
    case "PermissionDeniedError":
    case "SecurityError":
      return "Доступ к микрофону запрещён. Разрешите его для этого сайта в настройках браузера и попробуйте снова.";
    case "NotFoundError":
    case "DevicesNotFoundError":
    case "OverconstrainedError":
      return "Микрофон не найден. Подключите микрофон и попробуйте снова.";
    case "NotReadableError":
    case "TrackStartError":
    case "AbortError":
      return "Микрофон занят другим приложением или недоступен.";
    default:
      return "Не удалось включить микрофон.";
  }
}

function transcribeError(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.code === "timeout") return "Распознавание не уложилось во время ожидания. Попробуйте ещё раз.";
    if (error.code === "network_error") return "Нет связи с сервером — запись не распознана. Попробуйте ещё раз.";
    if (error.message) return error.message;
  }
  return "Не удалось распознать речь. Попробуйте ещё раз.";
}

const serverTranscribe = (audio: Blob, durationMs: number, signal: AbortSignal) =>
  api.transcribe(audio, durationMs, { signal }).then((response) => response.text);

export function useVoiceDictation(options: VoiceDictationOptions): VoiceDictation {
  const [state, setStateValue] = useState<DictationState>("idle");
  const [elapsedMs, setElapsed] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState("");
  const latest = useRef(options);
  latest.current = options;
  const stateRef = useRef<DictationState>("idle");
  const attemptRef = useRef(0); // bumping it orphans every callback of the previous attempt
  const streamRef = useRef<MediaStream | null>(null);
  const recorderRef = useRef<MediaRecorder | null>(null);
  const timerRef = useRef<number | null>(null);
  const uploadRef = useRef<AbortController | null>(null);

  const setState = useCallback((next: DictationState) => {
    stateRef.current = next;
    setStateValue(next);
  }, []);

  /** Stops the clock and every microphone track (the browser's recording indicator goes off). */
  const release = useCallback(() => {
    if (timerRef.current !== null) {
      window.clearInterval(timerRef.current);
      timerRef.current = null;
    }
    streamRef.current?.getTracks().forEach((track) => track.stop());
    streamRef.current = null;
  }, []);

  const fail = useCallback(
    (message: string) => {
      release();
      setState("error");
      setError(message);
      setElapsed(0);
    },
    [release, setState],
  );

  const abandon = useCallback(
    (announce: boolean) => {
      attemptRef.current += 1;
      const recorder = recorderRef.current;
      recorderRef.current = null;
      if (recorder && recorder.state !== "inactive") {
        recorder.ondataavailable = null;
        recorder.onstop = null;
        try {
          recorder.stop();
        } catch {
          // already stopped by the browser
        }
      }
      release();
      uploadRef.current?.abort();
      uploadRef.current = null;
      const was = stateRef.current;
      if (was !== "idle") {
        setState("idle");
        setElapsed(0);
        if (announce && was !== "error") setNotice("Запись отменена.");
      }
    },
    [release, setState],
  );

  const cancel = useCallback(() => abandon(true), [abandon]);

  const finish = useCallback(() => {
    const recorder = recorderRef.current;
    if (stateRef.current !== "recording" || !recorder) return;
    if (recorder.state !== "inactive") recorder.stop(); // → onstop: release the microphone and send
  }, []);
  const finishRef = useRef(finish);
  finishRef.current = finish;

  const send = useCallback(
    (attempt: number, audio: Blob, durationMs: number, atLimit: boolean) => {
      setState("transcribing");
      setNotice(
        atLimit ? `Запись остановлена: достигнут предел ${latest.current.maxSeconds} секунд. Распознаю речь…` : "Распознаю речь…",
      );
      const controller = new AbortController();
      uploadRef.current = controller;
      const transcribe = latest.current.transcribe ?? serverTranscribe;
      transcribe(audio, durationMs, controller.signal)
        .then((text) => {
          if (attempt !== attemptRef.current) return;
          uploadRef.current = null;
          const clean = text.trim();
          if (!clean) {
            fail("Речь не распознана. Попробуйте ещё раз ближе к микрофону.");
            return;
          }
          setState("idle");
          setElapsed(0);
          setNotice("");
          latest.current.onText(clean);
        })
        .catch((err: unknown) => {
          if (attempt !== attemptRef.current || isCancelled(err)) return;
          uploadRef.current = null;
          fail(transcribeError(err));
        });
    },
    [fail, setState],
  );

  const start = useCallback(() => {
    const current = stateRef.current;
    if (current === "requesting" || current === "recording" || current === "transcribing") return; // no double start
    setError(null);
    const unsupported = dictationSupport();
    if (unsupported) {
      setState("error");
      setError(unsupported);
      return;
    }
    const attempt = ++attemptRef.current;
    setState("requesting");
    setNotice("Включаю микрофон…");
    navigator.mediaDevices
      .getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } })
      .then((media) => {
        if (attempt !== attemptRef.current) {
          media.getTracks().forEach((track) => track.stop()); // cancelled while the permission prompt was open
          return;
        }
        streamRef.current = media;
        const type = pickRecorderType();
        let recorder: MediaRecorder;
        try {
          recorder = new MediaRecorder(media, { ...(type ? { mimeType: type } : {}), audioBitsPerSecond: BITS_PER_SECOND });
        } catch {
          fail("Браузер не смог начать запись звука.");
          return;
        }
        const chunks: Blob[] = [];
        let bytes = 0;
        let atLimit = false;
        const startedAt = Date.now();
        recorder.ondataavailable = (event: BlobEvent) => {
          if (attempt !== attemptRef.current || event.data.size === 0) return;
          chunks.push(event.data);
          bytes += event.data.size;
          if (bytes > latest.current.maxBytes) {
            abandon(false);
            fail(`Запись больше ${Math.floor(latest.current.maxBytes / (1024 * 1024))} МБ. Сократите вопрос.`);
          }
        };
        recorder.onstop = () => {
          if (attempt !== attemptRef.current) return;
          recorderRef.current = null;
          release();
          const durationMs = Date.now() - startedAt;
          const audio = new Blob(chunks, { type: recorder.mimeType || type || "audio/webm" });
          if (durationMs < MIN_RECORDING_MS || audio.size === 0) {
            fail("Запись слишком короткая. Нажмите на микрофон и скажите вопрос.");
            return;
          }
          send(attempt, audio, durationMs, atLimit);
        };
        recorder.onerror = () => {
          if (attempt !== attemptRef.current) return;
          abandon(false);
          fail("Запись прервалась: микрофон отключён или недоступен.");
        };
        recorderRef.current = recorder;
        recorder.start(CHUNK_MS);
        setState("recording");
        setElapsed(0);
        const limit = latest.current.maxSeconds;
        setNotice(`Идёт запись. Нажмите «Завершить», когда закончите (не дольше ${limit} секунд).`);
        timerRef.current = window.setInterval(() => {
          const elapsed = Date.now() - startedAt;
          setElapsed(Math.floor(elapsed / 1000) * 1000);
          if (elapsed >= latest.current.maxSeconds * 1000) {
            atLimit = true;
            finishRef.current();
          }
        }, TICK_MS);
      })
      .catch((err: unknown) => {
        if (attempt !== attemptRef.current) return;
        fail(microphoneError(err));
      });
  }, [abandon, fail, release, send, setState]);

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
