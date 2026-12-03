/// <reference types="vite/client" />

interface ImportMetaEnv {
  /**
   * Build profile of the optional Tracker Sync extension (src/extensions/registry.ts): "off" leaves its code out of
   * the bundle; any other value (or none) includes it. Read at BUILD time only.
   */
  readonly VITE_SKH_EXT_TRACKER_SYNC?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
