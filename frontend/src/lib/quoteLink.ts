/*
 * DEF-23: a link to a quoted passage of a document — entity evidence (M9) or a relation candidate (M10). The API gives
 * the exact excerpt of the Markdown body, its section heading and its start offset; the link carries all three and the
 * document page finds that occurrence in the rendered text, marks it and scrolls to it. Nothing here trusts the quote
 * as markup: it is only searched for as text.
 */

export interface QuoteTarget {
  /** The excerpt exactly as in the Markdown body. */
  quote: string;
  /** The heading of the section that holds it (as written in the body). */
  section: string | null;
  /** The start offset of the excerpt in the Markdown body. */
  at: number | null;
}

/** The longest quote a link carries (the API's excerpts are ≤ 500 characters). */
const MAX_QUOTE = 600;

/** `/documents/ID?quote=…&section=…&at=…` — or the plain path when there is no quote. */
export function quoteHref(path: string, quote: string | null, section: string | null, at: number | null): string {
  if (!quote) return path;
  const params = new URLSearchParams({ quote: quote.slice(0, MAX_QUOTE) });
  if (section) params.set("section", section);
  if (at !== null && at >= 0) params.set("at", String(at));
  return `${path}?${params.toString()}`;
}

export function readQuoteTarget(search: string): QuoteTarget | null {
  const params = new URLSearchParams(search);
  const quote = params.get("quote")?.slice(0, MAX_QUOTE).trim();
  if (!quote) return null;
  const at = Number(params.get("at"));
  return { quote, section: params.get("section") || null, at: params.has("at") && Number.isInteger(at) && at >= 0 ? at : null };
}

/** Inline Markdown markup that never reaches the rendered text of a quote (code ticks, emphasis stars): ignored on both sides. */
const MARKUP = new Set(["`", "*"]);

/** One character for comparison: lower case, unless that changes its length (the text map is per character). */
function fold(ch: string): string {
  const lower = ch.toLocaleLowerCase("ru");
  return lower.length === ch.length ? lower : ch;
}

/** For comparing a heading or a quote with rendered text: no markup, one space, no case. */
export function plainText(text: string): string {
  let out = "";
  for (const ch of text) {
    if (MARKUP.has(ch)) continue;
    if (/\s/.test(ch)) {
      if (out && !out.endsWith(" ")) out += " ";
    } else out += fold(ch);
  }
  return out.trimEnd();
}

/** Which occurrence of `quote` in the Markdown body starts at `at` (0 — the first); null when it does not. */
export function occurrenceAt(markdown: string, quote: string, at: number | null): number | null {
  if (at === null || markdown.slice(at, at + quote.length) !== quote) return null;
  let count = 0;
  for (let index = markdown.indexOf(quote); index >= 0 && index < at; index = markdown.indexOf(quote, index + quote.length)) count += 1;
  return count;
}

interface Flat {
  text: string;
  /** For every character of `text`: the text node and the offset in it. */
  at: { node: Text; offset: number }[];
}

/** The rendered text of `root` as one lower-cased string with single spaces, mapped back to its text nodes. */
function flatten(root: Element): Flat {
  const flat: Flat = { text: "", at: [] };
  const walker = root.ownerDocument.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  for (let node = walker.nextNode() as Text | null; node; node = walker.nextNode() as Text | null) {
    const value = node.data;
    for (let i = 0; i < value.length; i += 1) {
      const ch = value[i] as string;
      if (MARKUP.has(ch)) continue;
      if (/\s/.test(ch)) {
        if (flat.text.length === 0 || flat.text.endsWith(" ")) continue;
        flat.text += " ";
      } else {
        flat.text += fold(ch);
      }
      flat.at.push({ node, offset: i });
    }
  }
  return flat;
}

/**
 * The range of the quote in the rendered text: the `occurrence`-th match when given, else the first match after the
 * `after` element (the section heading), else the first match; null when the text does not hold it.
 */
export function findQuote(root: Element, quote: string, occurrence: number | null, after: Element | null): Range | null {
  const needle = plainText(quote);
  if (!needle) return null;
  const flat = flatten(root);
  const starts: number[] = [];
  for (let index = flat.text.indexOf(needle); index >= 0; index = flat.text.indexOf(needle, index + needle.length)) starts.push(index);
  if (!starts.length) return null;
  const follows = (index: number) =>
    !after || Boolean(after.compareDocumentPosition(flat.at[index]!.node) & Node.DOCUMENT_POSITION_FOLLOWING);
  const start = (occurrence !== null ? starts[occurrence] : undefined) ?? starts.find(follows) ?? (starts[0] as number);
  const first = flat.at[start]!;
  const last = flat.at[start + needle.length - 1]!;
  const range = root.ownerDocument.createRange();
  range.setStart(first.node, first.offset);
  range.setEnd(last.node, last.offset + 1);
  return range;
}

/** The block (paragraph, list item, cell, heading…) that holds a node, inside `root`. */
export function blockOf(node: Node, root: Element): HTMLElement | null {
  const element = node instanceof Element ? node : node.parentElement;
  const block = element?.closest<HTMLElement>("p, li, td, th, blockquote, pre, h1, h2, h3, h4, h5, h6, dd, dt");
  return block && root.contains(block) ? block : null;
}

// --- the mark (CSS Custom Highlight API where the browser has it; the block is marked in any case) -----------

const HIGHLIGHT = "skh-doc-quote";

function registry(): { highlights: { set: (name: string, h: unknown) => void; delete: (name: string) => void }; Highlight: new (...ranges: Range[]) => unknown } | null {
  const css = (globalThis as { CSS?: { highlights?: { set: (name: string, h: unknown) => void; delete: (name: string) => void } } }).CSS;
  const Highlight = (globalThis as { Highlight?: new (...ranges: Range[]) => unknown }).Highlight;
  return css?.highlights && Highlight ? { highlights: css.highlights, Highlight } : null;
}

export function markQuote(range: Range): void {
  const api = registry();
  if (api) api.highlights.set(HIGHLIGHT, new api.Highlight(range));
}

export function clearQuoteMark(): void {
  registry()?.highlights.delete(HIGHLIGHT);
}
