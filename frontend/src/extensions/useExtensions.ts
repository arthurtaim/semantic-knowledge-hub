import { useEffect, useMemo, useState } from "react";
import { ApiError, api } from "../api/client";
import type { ExtensionInfo, ExtensionState } from "../api/types";
import { FRONTEND_EXTENSIONS, type ExtensionSlotName, type ExtensionSlots } from "./registry";

/*
 * GET /api/extensions: read once per page load and shared by every slot. An older backend without the route (404),
 * an empty list and an unreadable answer all mean «no extensions» — the core then fills no slot and calls no module
 * route. A failure other than 404 (network, 5xx) is not remembered: a slot mounted later asks again.
 */

const STATES: readonly ExtensionState[] = ["not_installed", "disabled", "enabled", "error"];
const NONE: readonly ExtensionInfo[] = [];

let cached: readonly ExtensionInfo[] | null = null;
let pending: Promise<readonly ExtensionInfo[]> | null = null;

const isRecord = (value: unknown): value is Record<string, unknown> => typeof value === "object" && value !== null && !Array.isArray(value);

/** Keeps the well-formed items only (an unknown state or a malformed item is ignored, never trusted). */
function normalise(body: unknown): readonly ExtensionInfo[] {
  if (!isRecord(body) || !Array.isArray(body.items)) return NONE;
  return body.items.flatMap((item: unknown): ExtensionInfo[] => {
    if (!isRecord(item) || typeof item.id !== "string" || !STATES.includes(item.state as ExtensionState)) return [];
    return [
      {
        id: item.id,
        title: typeof item.title === "string" ? item.title : item.id,
        installed: item.installed === true,
        enabled: item.enabled === true,
        state: item.state as ExtensionState,
        version: typeof item.version === "string" ? item.version : null,
        capabilities: Array.isArray(item.capabilities) ? item.capabilities.filter((c): c is string => typeof c === "string") : [],
        message: typeof item.message === "string" ? item.message : "",
      },
    ];
  });
}

/** The backend's extension list (one request per page load; concurrent callers share it). */
export function loadExtensions(): Promise<readonly ExtensionInfo[]> {
  if (cached) return Promise.resolve(cached);
  if (pending) return pending;
  const request: Promise<readonly ExtensionInfo[]> = api
    .extensions()
    .then(normalise, (error: unknown) => {
      if (error instanceof ApiError && error.status === 404) return NONE; // an older backend: no extensions at all
      throw error;
    })
    .then(
      (items) => {
        if (pending === request) {
          cached = items;
          pending = null;
        }
        return items;
      },
      () => {
        if (pending === request) pending = null;
        return NONE;
      },
    );
  pending = request;
  return request;
}

/** Tests: every test asks its own mocked API. */
export function forgetExtensions(): void {
  cached = null;
  pending = null;
}

/** The backend's extensions; empty until the list is read (and when it cannot be). */
export function useExtensions(): readonly ExtensionInfo[] {
  const [items, setItems] = useState<readonly ExtensionInfo[] | null>(cached);
  useEffect(() => {
    if (items) return undefined;
    let live = true;
    void loadExtensions().then((next) => {
      if (live) setItems(next);
    });
    return () => {
      live = false;
    };
  }, [items]);
  return items ?? NONE;
}

export type SlotFill<S extends ExtensionSlotName> = NonNullable<ExtensionSlots[S]> & { id: string };

/** The fills of a slot: included in this build, installed on the backend and serving this slot. */
export function slotFills<S extends ExtensionSlotName>(slot: S, items: readonly ExtensionInfo[]): SlotFill<S>[] {
  return FRONTEND_EXTENSIONS.flatMap((extension) => {
    const fill = extension.slots[slot];
    const info = items.find((item) => item.id === extension.id);
    if (!fill || !info || !info.installed || info.state === "not_installed" || !info.capabilities.includes(slot)) return [];
    return [{ ...fill, id: extension.id } as SlotFill<S>];
  });
}

export function useExtensionSlot<S extends ExtensionSlotName>(slot: S): SlotFill<S>[] {
  const items = useExtensions();
  return useMemo(() => slotFills(slot, items), [slot, items]);
}
