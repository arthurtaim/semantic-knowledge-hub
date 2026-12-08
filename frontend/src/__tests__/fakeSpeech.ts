import { vi } from "vitest";

/*
 * A stand-in for the browser's Web Speech API (docs/SPEECH_TO_TEXT.md): `SpeechRecognition` with the on-device extension
 * (`available` / `install` / `processLocally`, Chrome 139+). Tests drive it by hand: `listen()` (permission granted,
 * the microphone is on), `hear()` (final results), `fail()` (an error event, then `end`), `end()`.
 */

export type Availability = "available" | "downloadable" | "downloading" | "unavailable";

interface FakeResult {
  readonly isFinal: boolean;
  readonly length: number;
  readonly [index: number]: { transcript: string; confidence: number };
}

export class FakeRecognition {
  lang = "";
  continuous = false;
  interimResults = true;
  maxAlternatives = 0;
  /** An accessor on the prototype, defined per installation like the real interface (`declare`: no own field shadows it). */
  declare processLocally: boolean | undefined;
  /** `processLocally` as it was when start() ran (the browser reads it then). */
  processLocallyAtStart: boolean | undefined;
  onstart: ((event: Event) => void) | null = null;
  onaudiostart: ((event: Event) => void) | null = null;
  onresult: ((event: { resultIndex: number; results: FakeResult[] }) => void) | null = null;
  onerror: ((event: { error: string }) => void) | null = null;
  onend: ((event: Event) => void) | null = null;
  readonly results: FakeResult[] = [];
  started = false;
  stopped = false;
  aborted = false;
  start = vi.fn(() => {
    this.started = true;
    this.processLocallyAtStart = this.processLocally;
  });
  stop = vi.fn(() => {
    this.stopped = true;
  });
  abort = vi.fn(() => {
    this.aborted = true;
  });

  /** The permission was granted and the microphone is on. */
  listen() {
    this.onstart?.(new Event("start"));
    this.onaudiostart?.(new Event("audiostart"));
  }

  /** Final results, appended to the session's list (Chrome numbers them from the start of the session). */
  hear(...phrases: string[]) {
    const from = this.results.length;
    for (const phrase of phrases) this.results.push(Object.assign([{ transcript: phrase, confidence: 0.9 }], { isFinal: true }));
    this.onresult?.({ resultIndex: from, results: this.results });
  }

  /** A not-final hypothesis: never part of the text. */
  guess(phrase: string) {
    this.onresult?.({
      resultIndex: this.results.length,
      results: [...this.results, Object.assign([{ transcript: phrase, confidence: 0.3 }], { isFinal: false })],
    });
  }

  /** Chrome sometimes reports the whole list again from index 0. */
  repeatAll() {
    this.onresult?.({ resultIndex: 0, results: this.results });
  }

  fail(code: string) {
    this.onerror?.({ error: code });
    this.end();
  }

  end() {
    this.onend?.(new Event("end"));
  }
}

export interface FakeSpeech {
  readonly instances: FakeRecognition[];
  readonly available: ReturnType<typeof vi.fn>;
  readonly install: ReturnType<typeof vi.fn>;
  /** The latest recogniser (fails the test when none was created). */
  last(): FakeRecognition;
}

/**
 * Installs the fake as `window.SpeechRecognition` (or the prefixed `webkitSpeechRecognition`). `availability: null` =
 * a browser without the on-device extension (no `available` / `install`); "reject" = `available()` throws.
 */
export function installFakeSpeech(
  options: {
    availability?: Availability | null | "reject";
    installs?: boolean;
    prefixed?: boolean;
    startThrows?: boolean;
    /** false = a browser with `available()` but without the `processLocally` attribute (an older or forked Chromium). */
    localAttribute?: boolean;
  } = {},
): FakeSpeech {
  const instances: FakeRecognition[] = [];
  class Recognition extends FakeRecognition {
    constructor() {
      super();
      instances.push(this);
      if (options.startThrows) {
        this.start = vi.fn(() => {
          throw new DOMException("already started", "InvalidStateError");
        });
      }
    }
  }
  const availability = options.availability === undefined ? "available" : options.availability;
  const available = vi.fn<(request: { langs: string[]; processLocally: boolean }) => Promise<Availability | null>>(async () => {
    if (availability === "reject") throw new DOMException("blocked", "NotAllowedError");
    return availability;
  });
  const install = vi.fn<(request: { langs: string[]; processLocally?: boolean }) => Promise<boolean>>(async () => options.installs ?? true);
  if (availability !== null) Object.assign(Recognition, { available, install });
  if (options.localAttribute !== false) {
    const values = new WeakMap<object, boolean>();
    Object.defineProperty(Recognition.prototype, "processLocally", {
      configurable: true,
      get(this: object) {
        return values.get(this) ?? false;
      },
      set(this: object, value: boolean) {
        values.set(this, value);
      },
    });
  }
  vi.stubGlobal(options.prefixed ? "webkitSpeechRecognition" : "SpeechRecognition", Recognition);
  return {
    instances,
    available,
    install,
    last() {
      const recognition = instances.at(-1);
      if (!recognition) throw new Error("no SpeechRecognition was created");
      return recognition;
    },
  };
}
