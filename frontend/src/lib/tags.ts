/** Tag metadata and pure helpers for /<tag> search autocomplete and filtering. */

export interface TagInfo {
  slug: string;
  label_de: string;
  label_en: string;
  color: string;
  builtin: boolean;
  count: number;
}

export interface SlashToken {
  start: number;
  end: number;
  prefix: string;
}

const VALID_COLORS = new Set([
  'amber',
  'red',
  'blue',
  'teal',
  'indigo',
  'violet',
  'emerald',
  'sky',
  'green',
  'rose',
  'orange',
  'cyan',
  'slate',
  'pink',
]);

/** Lower-case and drop accents so "Behörde" matches "behorde". */
export function foldTag(text: string): string {
  return text
    .normalize('NFKD')
    .replace(/\p{M}/gu, '')
    .toLowerCase();
}

export function tagLabel(tag: TagInfo, lang: 'de' | 'en'): string {
  return lang === 'de' ? tag.label_de : tag.label_en;
}

export function findTag(slug: string, catalog: readonly TagInfo[]): TagInfo | undefined {
  return catalog.find((item) => item.slug === slug);
}

export function tagLabelBySlug(
  slug: string,
  catalog: readonly TagInfo[],
  lang: 'de' | 'en',
): string {
  const item = findTag(slug, catalog);
  return item ? tagLabel(item, lang) : slug;
}

export function tagColorClass(slug: string, catalog: readonly TagInfo[]): string {
  const color = findTag(slug, catalog)?.color ?? 'slate';
  return VALID_COLORS.has(color) ? `t-${color}` : 't-slate';
}

/** Extract folded /<tag> tokens already present in the query, optionally excluding an active token slice. */
export function extractQueryTags(
  query: string,
  exclude?: Pick<SlashToken, 'start' | 'end'> | null,
): string[] {
  const text = exclude ? `${query.slice(0, exclude.start)} ${query.slice(exclude.end)}` : query;
  const tags: string[] = [];
  for (const token of text.split(/\s+/)) {
    if (token.startsWith('/') && token.length > 1) {
      const folded = foldTag(token.slice(1));
      if (folded && !tags.includes(folded)) tags.push(folded);
    }
  }
  return tags;
}

/**
 * Return the active /<prefix> token at the caret if the caret sits inside a
 * whitespace-delimited token starting with "/".
 */
export function activeSlashToken(value: string, cursor: number): SlashToken | null {
  const pos = Math.max(0, Math.min(cursor, value.length));
  let start = pos;
  while (start > 0 && !/\s/.test(value[start - 1])) start -= 1;
  if (value[start] !== '/') return null;

  let end = pos;
  while (end < value.length && !/\s/.test(value[end])) end += 1;
  const token = value.slice(start, pos);
  if (token.indexOf('/', 1) !== -1) return null;

  return {
    start,
    end,
    prefix: token.slice(1),
  };
}

/**
 * Filter currently used tags (count > 0) matching the typed prefix, excluding
 * tags already selected elsewhere in the query.
 */
export function matchingTags(
  catalog: readonly TagInfo[],
  prefix: string,
  lang: 'de' | 'en',
  alreadySelected: readonly string[] = [],
): TagInfo[] {
  const selected = new Set(alreadySelected.map(foldTag));
  const needle = foldTag(prefix.trim());
  const matches: { tag: TagInfo; rank: number }[] = [];

  for (const tag of catalog) {
    if (tag.count <= 0) continue;
    if (selected.has(foldTag(tag.slug))) continue;
    const candidates = [foldTag(tag.slug), foldTag(tag.label_de), foldTag(tag.label_en)];
    if (!needle) {
      matches.push({ tag, rank: 0 });
      continue;
    }
    if (candidates.some((item) => item.startsWith(needle))) {
      matches.push({ tag, rank: 0 });
    } else if (candidates.some((item) => item.includes(needle))) {
      matches.push({ tag, rank: 1 });
    }
  }

  return matches
    .sort((a, b) => a.rank - b.rank || b.tag.count - a.tag.count || a.tag.slug.localeCompare(b.tag.slug))
    .map((entry) => entry.tag);
}

/** Replace a slash token with `/<slug> ` without introducing double spaces. */
export function applySlashTag(
  value: string,
  token: Pick<SlashToken, 'start' | 'end'>,
  slug: string,
): { value: string; cursor: number } {
  const before = value.slice(0, token.start);
  const after = value.slice(token.end);
  const inserted = `/${slug}`;
  const needsSpace = !after || !/^\s/.test(after);
  const suffix = needsSpace ? ` ${after}` : after;
  const cursor = before.length + inserted.length + 1;
  return {
    value: `${before}${inserted}${suffix}`,
    cursor,
  };
}

/** Toggle a `/<slug>` filter token inside a search query. */
export function toggleTagInQuery(query: string, slug: string): string {
  const target = foldTag(slug);
  const tokens = query.split(/\s+/).filter(Boolean);
  const kept = tokens.filter(
    (token) => !(token.startsWith('/') && foldTag(token.slice(1)) === target),
  );
  if (kept.length !== tokens.length) {
    return kept.join(' ');
  }
  return [...tokens, `/${slug}`].join(' ');
}
