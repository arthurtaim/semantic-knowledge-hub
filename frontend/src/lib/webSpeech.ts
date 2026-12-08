import { SpeechInputError, type SpeechAdapter, type SpeechErrorCode, type SpeechSession, type SpeechStartOptions } from "./speechInput";

/*
 * Dictation through the browser's Web Speech API (docs/SPEECH_TO_TEXT.md) — Google Chrome first; the corporate
 * Chromium browser uses the same adapter until a recogniser of its own is built and verified there.
 *
 * On the device whenever the browser can: `SpeechRecognition.available({langs, processLocally: true})` (Chrome 139+)
 * says whether the language pack is installed, and `processLocally = true` keeps audio and text on the device. When it
 * cannot, the browser's CLOUD service (audio goes to the browser vendor) is used only with `allowCloud`
 * (STT_ALLOW_CLOUD=true); otherwise nothing starts. A missing pack is requested with
 * `install({langs, processLocally: true})` (a model download, no audio — without `processLocally` Chrome declines) so
 * that the next dictation can stay on the device. Capabilities are detected, never the User-Agent.
 */

type Availability = "available" | "downloadable" | "downloading" | "unavailable";

interface RecognitionResultList {
  readonly length: number;
  readonly [index: number]: { readonly isFinal: boolean; readonly [alternative: number]: { readonly transcript: string } | undefined } | undefined;
}

/** The part of SpeechRecognition this adapter uses (not in TypeScript's DOM library). */
interface Recognition {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  maxAlternatives: number;
  processLocally?: boolean;
  onstart: (() => void) | null;
  onaudiostart: (() => void) | null;
  onresult: ((event: { resultIndex: number; results: RecognitionResultList }) => void) | null;
  onerror: ((event: { error: string }) => void) | null;
  onend: (() => void) | null;
  start(): void;
  stop(): void;
  abort(): void;
}

interface RecognitionClass {
  new (): Recognition;
  readonly prototype: object;
  available?: (options: { langs: string[]; processLocally: boolean }) => Promise<Availability>;
  install?: (options: { langs: string[]; processLocally: boolean }) => Promise<boolean>;
}

/** Browser error codes (SpeechRecognitionErrorEvent.error); `no-speech` is not an error here — it is an empty text. */
const BROWSER_ERRORS: Record<string, SpeechErrorCode> = {
  "not-allowed": "not_allowed",
  "audio-capture": "no_microphone",
  network: "network",
  "service-not-allowed": "service_blocked",
  "language-not-supported": "language",
};

function recognitionClass(): RecognitionClass | null {
  if (typeof window === "undefined") return null;
  const scope = window as unknown as { SpeechRecognition?: RecognitionClass; webkitSpeechRecognition?: RecognitionClass };
  return scope.SpeechRecognition ?? scope.webkitSpeechRecognition ?? null;
}

/** Both halves of the on-device extension: the availability check and the attribute that keeps a session local. */
function canRecogniseLocally(Recognition: RecognitionClass): Recognition is RecognitionClass & Required<Pick<RecognitionClass, "available">> {
  return typeof Recognition.available === "function" && "processLocally" in Recognition.prototype;
}

/** Languages whose pack the browser declined to install (per recogniser class): «not on the device», not «loading». */
const declinedPacks = new WeakMap<RecognitionClass, Set<string>>();

function requestPack(Recognition: RecognitionClass, lang: string) {
  if (typeof Recognition.install !== "function") return;
  const declined = declinedPacks.get(Recognition) ?? new Set<string>();
  declinedPacks.set(Recognition, declined);
  const remember = (installed: boolean) => (installed ? declined.delete(lang) : declined.add(lang));
  // Still inside the click: the browser may download its language pack (no audio involved) for the next dictation.
  Recognition.install({ langs: [lang], processLocally: true }).then(remember, () => remember(false));
}

/** true = on the device; false = the browser's cloud (only when allowed). Throws SpeechInputError when neither may run. */
async function onDevice(Recognition: RecognitionClass, lang: string, allowCloud: boolean): Promise<boolean> {
  let status: Availability = "unavailable";
  if (canRecogniseLocally(Recognition)) {
    try {
      status = await Recognition.available({ langs: [lang], processLocally: true });
    } catch {
      status = "unavailable"; // e.g. blocked by Permissions-Policy
    }
  }
  if (status === "available") return true;
  const preparing = status === "downloadable" || status === "downloading";
  const declined = declinedPacks.get(Recognition)?.has(lang) === true; // read before asking again
  if (preparing) requestPack(Recognition, lang);
  if (allowCloud) return false;
  throw new SpeechInputError(preparing && !declined ? "local_preparing" : "local_unavailable");
}

function startSession({ lang, allowCloud }: SpeechStartOptions): SpeechSession {
  let recognition: Recognition | null = null;
  let over = false; // ended, failed or cancelled: nothing settles twice
  const heard: string[] = []; // final results by their index in the session (Chrome may repeat the list)
  let failure: SpeechErrorCode | null = null;
  let resolveListening: () => void = () => undefined;
  let resolveText: (text: string) => void = () => undefined;
  let reject: (error: SpeechInputError) => void = () => undefined;
  const listening = new Promise<void>((resolve, rejectListening) => {
    resolveListening = resolve;
    reject = (error) => rejectListening(error);
  });
  const text = new Promise<string>((resolve, rejectText) => {
    resolveText = resolve;
    const rejectListening = reject;
    reject = (error) => {
      rejectListening(error);
      rejectText(error);
    };
  });
  // The caller may not wait for both: a rejection is never «unhandled».
  listening.catch(() => undefined);
  text.catch(() => undefined);

  const settleFailure = (code: SpeechErrorCode) => {
    over = true;
    reject(new SpeechInputError(code));
  };
  const detach = (target: Recognition) => {
    target.onstart = target.onaudiostart = target.onresult = target.onerror = target.onend = null;
  };

  const run = async () => {
    const Recognition = recognitionClass();
    if (!Recognition) throw new SpeechInputError("unsupported");
    const local = await onDevice(Recognition, lang, allowCloud);
    if (over) return; // cancelled while the browser was asked
    const target = new Recognition();
    target.lang = lang;
    target.continuous = true; // pauses between phrases do not end the dictation; «Завершить» does
    target.interimResults = false;
    target.maxAlternatives = 1;
    if (local) target.processLocally = true;
    target.onstart = target.onaudiostart = () => resolveListening();
    target.onresult = (event) => {
      for (let index = event.resultIndex; index < event.results.length; index += 1) {
        const result = event.results[index];
        if (result?.isFinal) heard[index] = result[0]?.transcript ?? "";
      }
    };
    target.onerror = (event) => {
      if (event.error === "no-speech") return; // silence: an empty text
      // On the device without the cloud permission, a refused service means the pack is gone: «not on the device».
      failure ??= event.error === "service-not-allowed" && local && !allowCloud ? "local_unavailable" : (BROWSER_ERRORS[event.error] ?? "failed");
    };
    target.onend = () => {
      detach(target);
      recognition = null;
      if (over) return;
      if (failure) {
        settleFailure(failure);
        return;
      }
      over = true;
      resolveListening();
      resolveText(
        heard
          .map((part) => part.trim())
          .filter(Boolean)
          .join(" "),
      );
    };
    recognition = target;
    target.start();
  };
  run().catch((error: unknown) => {
    if (recognition) detach(recognition);
    recognition = null;
    if (!over) settleFailure(error instanceof SpeechInputError ? error.code : "failed");
  });

  return {
    listening,
    text,
    finish() {
      recognition?.stop(); // the browser delivers the last results, then `end`
    },
    cancel() {
      if (over) return;
      const target = recognition;
      recognition = null;
      if (target) {
        detach(target);
        try {
          target.abort(); // releases the microphone at once
        } catch {
          // already ended by the browser
        }
      }
      settleFailure("aborted");
    },
  };
}

export const webSpeechAdapter: SpeechAdapter = {
  unsupportedReason({ allowCloud }) {
    if (typeof window !== "undefined" && window.isSecureContext === false) {
      return "Голосовой ввод работает только по защищённому соединению (HTTPS) или на localhost.";
    }
    const Recognition = recognitionClass();
    if (!Recognition) {
      return "Браузер не умеет распознавать речь. Откройте приложение в актуальном Google Chrome.";
    }
    if (!allowCloud && !canRecogniseLocally(Recognition)) {
      return "Этот браузер не умеет распознавать речь на этом устройстве, а облачное распознавание не разрешено настройками приложения. Откройте приложение в актуальном Google Chrome.";
    }
    return null;
  },
  start: startSession,
};
