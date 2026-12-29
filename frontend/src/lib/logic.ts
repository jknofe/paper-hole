/** The parts of the interface that decide something, kept free of the DOM. */

export interface Hit {
  id: number;
  name: string;
  modified: number;
  version: string;
  state: 'ok' | 'no text' | 'error';
  match: number | null;
  page: number;
  highlight: string[];
}

export interface Results {
  results: Hit[];
  ignored: string[];
  similar: string[];
}

export type Theme = 'light' | 'system' | 'dark';

/** Color class of a percentage: green, blue, amber or orange. */
export function matchClass(match: number | null): string {
  if (match === null) return '';
  if (match === 100) return 'm100';
  if (match >= 95) return 'm95';
  return match >= 86 ? 'm90' : 'm85';
}

/** Exact matches come first from the server; the similar ones follow them. */
export function splitSimilar(hits: Hit[]): [Hit[], Hit[]] {
  const first = hits.findIndex((hit) => hit.match !== null && hit.match < 95);
  return first < 0 ? [hits, []] : [hits.slice(0, first), hits.slice(first)];
}

export type Action = 'previous' | 'next' | 'up' | 'down' | 'search' | 'results' | 'leave-full';

export interface KeyContext {
  target: 'search' | 'radio' | 'other';
  full: boolean;
}

export function keyAction(
  event: { key: string; metaKey?: boolean; ctrlKey?: boolean; altKey?: boolean; shiftKey?: boolean },
  context: KeyContext,
): Action | null {
  if (event.metaKey || event.ctrlKey || event.altKey) return null;
  if (context.full && event.key === 'Escape') return 'leave-full';
  // In the search bar the arrows move the cursor and "/" is a letter.
  if (context.target === 'search') return event.key === 'Enter' ? 'results' : null;
  if (event.key === '/') return context.full ? null : 'search';
  if (context.target === 'radio' || event.shiftKey) return null;
  const arrows: Record<string, Action> = {
    ArrowLeft: 'previous',
    ArrowRight: 'next',
    ArrowUp: 'up',
    ArrowDown: 'down',
  };
  return arrows[event.key] ?? null;
}

/** The best match opens by itself; a refresh keeps the open document. */
export function selectIndex(hits: Hit[], keep: number | null): number {
  const kept = hits.findIndex((hit) => hit.id === keep);
  return kept < 0 ? 0 : kept;
}

export function step(index: number, by: number, length: number): number {
  return Math.max(0, Math.min(length - 1, index + by));
}

/** Documents to load ahead of the arrow keys. */
export function neighbours(hits: Hit[], index: number): Hit[] {
  return [hits[index + 1], hits[index - 1]].filter((hit) => hit !== undefined);
}

/** Calls that resolve after a newer call has started resolve to undefined. */
export function latestOnly<A extends unknown[], R>(call: (...args: A) => Promise<R>) {
  let newest = 0;
  return async (...args: A): Promise<R | undefined> => {
    const mine = ++newest;
    try {
      const result = await call(...args);
      return mine === newest ? result : undefined;
    } catch (error) {
      if (mine === newest) throw error;
      return undefined;
    }
  };
}

export function storedTheme(value: string | null): Theme {
  return value === 'light' || value === 'dark' ? value : 'system';
}

export function title(name: string): string {
  return name.replace(/\.pdf$/i, '');
}

const dates = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short', year: 'numeric' });

export function date(milliseconds: number): string {
  return dates.format(milliseconds);
}

export function fileUrl(hit: Hit): string {
  return `/api/documents/${hit.id}/file?v=${hit.version}`;
}
