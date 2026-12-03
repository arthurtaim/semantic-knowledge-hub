import { Component, Suspense, createElement, type ComponentType, type ReactNode } from "react";
import type { ExtensionSlotName, ExtensionSlotProps as SlotProps } from "./registry";
import { useExtensionSlot } from "./useExtensions";

/*
 * A place in a core page that an optional extension may fill (src/extensions/registry.ts). It renders nothing unless
 * the build includes the extension and GET /api/extensions lists the slot for it; the extension's code is loaded
 * lazily, and a chunk or render failure hides the fill without breaking the page around it.
 */

class ExtensionBoundary extends Component<{ onError?: () => void; children: ReactNode }, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  componentDidCatch() {
    this.props.onError?.();
  }

  render() {
    return this.state.failed ? null : this.props.children;
  }
}

interface ExtensionSlotProps<S extends ExtensionSlotName> {
  name: S;
  props: SlotProps[S];
  /** Only this extension's fill (a panel opened from that extension's own button). */
  only?: string;
  /** A fill failed to load or render; it is hidden. */
  onError?: (extensionId: string) => void;
}

export function ExtensionSlot<S extends ExtensionSlotName>({ name, props, only, onError }: ExtensionSlotProps<S>) {
  const fills = useExtensionSlot(name);
  return (
    <>
      {fills
        .filter((fill) => only === undefined || fill.id === only)
        .map((fill) => (
          <ExtensionBoundary key={fill.id} onError={onError ? () => onError(fill.id) : undefined}>
            <Suspense fallback={null}>{createElement(fill.Component as ComponentType<SlotProps[S]>, props)}</Suspense>
          </ExtensionBoundary>
        ))}
    </>
  );
}
