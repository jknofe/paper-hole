import { describe, expect, it } from 'vitest';
import {
  activeSlashToken,
  applySlashTag,
  extractQueryTags,
  matchingTags,
  tagColorClass,
  tagLabelBySlug,
  toggleTagInQuery,
  type TagInfo,
} from './tags';

const catalog: TagInfo[] = [
  { slug: 'bank', label_de: 'Bank', label_en: 'Banking', color: 'emerald', builtin: true, count: 12 },
  { slug: 'behorde', label_de: 'Behörde', label_en: 'Authority', color: 'indigo', builtin: true, count: 4 },
  { slug: 'rechnung', label_de: 'Rechnung', label_en: 'Invoice', color: 'amber', builtin: true, count: 9 },
  { slug: 'auto', label_de: 'Auto', label_en: 'Vehicle', color: 'slate', builtin: true, count: 0 },
  { slug: 'krankenkasse', label_de: 'Krankenkasse', label_en: 'Health Insurance', color: 'teal', builtin: true, count: 3 },
];

describe('slash token detection', () => {
  it('detects /<prefix> at the start or after whitespace', () => {
    expect(activeSlashToken('/', 1)).toEqual({ start: 0, end: 1, prefix: '' });
    expect(activeSlashToken('/ba', 3)).toEqual({ start: 0, end: 3, prefix: 'ba' });
    expect(activeSlashToken('/bank /re', 9)).toEqual({ start: 6, end: 9, prefix: 're' });
    expect(activeSlashToken('ing /bank foo', 7)).toEqual({ start: 4, end: 9, prefix: 'ba' });
  });

  it('ignores mid-word slashes and tokens after whitespace', () => {
    expect(activeSlashToken('a/b', 3)).toBeNull();
    expect(activeSlashToken('/bank ', 6)).toBeNull();
    expect(activeSlashToken('plain text', 5)).toBeNull();
    expect(activeSlashToken('/a/b', 4)).toBeNull();
  });
});

describe('tag matching and completion', () => {
  it('lists only used tags and excludes already selected ones', () => {
    expect(matchingTags(catalog, '', 'de').map((t) => t.slug)).toEqual([
      'bank',
      'rechnung',
      'behorde',
      'krankenkasse',
    ]);
    expect(matchingTags(catalog, '', 'de', ['bank']).map((t) => t.slug)).toEqual([
      'rechnung',
      'behorde',
      'krankenkasse',
    ]);
  });

  it('matches German umlauts and English labels with prefix ranked first', () => {
    expect(matchingTags(catalog, 'behö', 'de').map((t) => t.slug)).toEqual(['behorde']);
    expect(matchingTags(catalog, 'inv', 'en').map((t) => t.slug)).toEqual(['rechnung']);
    expect(matchingTags(catalog, 'kasse', 'de').map((t) => t.slug)).toEqual(['krankenkasse']);
  });

  it('replaces the active slash token without adding double spaces', () => {
    expect(applySlashTag('/ba', { start: 0, end: 3 }, 'bank')).toEqual({
      value: '/bank ',
      cursor: 6,
    });
    expect(applySlashTag('/ba ing-diba', { start: 0, end: 3 }, 'bank')).toEqual({
      value: '/bank ing-diba',
      cursor: 6,
    });
    expect(applySlashTag('ing /be', { start: 4, end: 7 }, 'behorde')).toEqual({
      value: 'ing /behorde ',
      cursor: 13,
    });
  });

  it('extracts and toggles tag tokens in a query', () => {
    expect(extractQueryTags('/bank ing-diba /Behörde')).toEqual(['bank', 'behorde']);
    expect(toggleTagInQuery('ing-diba', 'bank')).toBe('ing-diba /bank');
    expect(toggleTagInQuery('/bank ing-diba', 'bank')).toBe('ing-diba');
    expect(toggleTagInQuery('', 'rechnung')).toBe('/rechnung');
  });

  it('excludes only the active slash slice for umlauts, mid-token edits, and duplicates', () => {
    // Umlaut input keeps Behörde visible in suggestions.
    const umlaut = '/behörde';
    const umlautToken = activeSlashToken(umlaut, umlaut.length);
    expect(extractQueryTags(umlaut, umlautToken)).toEqual([]);
    expect(matchingTags(catalog, umlautToken!.prefix, 'de', extractQueryTags(umlaut, umlautToken)).map((t) => t.slug)).toEqual(['behorde']);

    // Mid-token cursor edit excludes the full /bank slice, not just prefix "ba".
    const mid = 'ing /bank';
    const midToken = activeSlashToken(mid, 7);
    expect(extractQueryTags(mid, midToken)).toEqual([]);
    expect(matchingTags(catalog, midToken!.prefix, 'de', extractQueryTags(mid, midToken)).map((t) => t.slug)).toEqual(['bank']);

    // Duplicate tag entry still excludes the earlier committed /bank token.
    const dup = '/bank /bank';
    const dupToken = activeSlashToken(dup, dup.length);
    expect(extractQueryTags(dup, dupToken)).toEqual(['bank']);
    expect(matchingTags(catalog, dupToken!.prefix, 'de', extractQueryTags(dup, dupToken))).toEqual([]);
  });

  it('resolves labels and safe color classes', () => {
    expect(tagLabelBySlug('behorde', catalog, 'de')).toBe('Behörde');
    expect(tagLabelBySlug('behorde', catalog, 'en')).toBe('Authority');
    expect(tagLabelBySlug('custom', catalog, 'en')).toBe('custom');
    expect(tagColorClass('bank', catalog)).toBe('t-emerald');
    expect(tagColorClass('unknown', catalog)).toBe('t-slate');
  });
});
