import type { SpeechToTextFeature } from "../api/types";

/*
 * The minimal speech-to-text adapter between the assistant composer and the browser (docs/SPEECH_TO_TEXT.md).
 * Composer and useVoiceDictation know only this contract; STT_ADAPTER (session `features.speech_to_text.adapter`)
 * picks the implementation in SPEECH_ADAPTERS (useVoiceDictation.ts). Speech is recognised in the browser — the
 * application's backend never receives audio or a transcript.
 */

export type SpeechAdapterId = Exclude<SpeechToTextFeature["adapter"], "disabled">;

/** Why a dictation failed; the composer turns it into a Russian sentence (useVoiceDictation). */
export type SpeechErrorCode =
  | "unsupported" // no speech recognition in this browser
  | "local_unavailable" // no recognition on the device, and the browser's cloud is not allowed
  | "local_preparing" // the browser is fetching its on-device language pack; try again shortly
  | "not_allowed" // the microphone permission was denied
  | "no_microphone" // no microphone, or it is busy
  | "network" // the browser's cloud service is unreachable
  | "service_blocked" // the browser refused its own recognition service (policy, settings)
  | "language" // the browser does not recognise this language
  | "aborted" // cancelled by the application
  | "failed";

export class SpeechInputError extends Error {
  constructor(readonly code: SpeechErrorCode) {
    super(code);
    this.name = "SpeechInputError";
  }
}

export interface SpeechStartOptions {
  /** BCP 47, e.g. "ru-RU". */
  lang: string;
  /** STT_ALLOW_CLOUD: may the browser use its CLOUD service (audio leaves the device) when it cannot recognise locally? */
  allowCloud: boolean;
}

/** One dictation: from the permission prompt to the final text. */
export interface SpeechSession {
  /** Resolves when the browser listens (permission granted, microphone on); rejects with SpeechInputError. */
  readonly listening: Promise<void>;
  /** The final text after finish() — or when the browser stops by itself; "" = nothing heard. Rejects with SpeechInputError. */
  readonly text: Promise<string>;
  /** Stop listening and keep what was heard. */
  finish(): void;
  /** Stop listening, drop everything and release the microphone; both promises reject with code `aborted`. */
  cancel(): void;
}

export interface SpeechAdapter {
  /** Why dictation cannot work in this browser with this permission — by feature detection only (no prompt, no network) — or null. */
  unsupportedReason(options: Pick<SpeechStartOptions, "allowCloud">): string | null;
  start(options: SpeechStartOptions): SpeechSession;
}

/**
 * The dictation language: Russian (the UI and team language) whenever the browser lists Russian at all — an English
 * Chrome with Russian second still dictates Russian; English only for a browser that lists English and no Russian.
 */
export function dictationLanguage(preferred: readonly string[] = typeof navigator === "undefined" ? [] : navigator.languages ?? []): "ru-RU" | "en-US" {
  const languages = preferred.map((tag) => tag.toLowerCase().split("-")[0]);
  if (languages.includes("ru")) return "ru-RU";
  return languages.includes("en") ? "en-US" : "ru-RU";
}
