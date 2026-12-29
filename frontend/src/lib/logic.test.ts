import { describe, expect, it } from 'vitest';
import {
  byDate,
  dateKeys,
  type Hit,
  importUrl,
  keyAction,
  latestOnly,
  matchClass,
  neighbours,
  selectIndex,
  splitSimilar,
  step,
  storedTheme,
  title,
  treeOrder,
} from './logic';

const hit = (id: number, similar = false) => ({ id, similar }) as Hit;

describe('match colors', () => {
  it('uses green, blue, amber and orange', () => {
    expect([100, 99, 95, 94, 86, 85, 50, null].map(matchClass)).toEqual([
      'm100',
      'm95',
      'm95',
      'm90',
      'm90',
      'm85',
      'm85',
      '',
    ]);
  });
});

describe('result list', () => {
  const hits = [hit(1), hit(2), hit(3, true), hit(4, true)];

  it('puts similar results below the divider', () => {
    expect(splitSimilar(hits).map((part) => part.map((h) => h.id))).toEqual([
      [1, 2],
      [3, 4],
    ]);
    expect(splitSimilar([hit(1)])[1]).toEqual([]);
    expect(splitSimilar([hit(1, true)])[0]).toEqual([]);
  });

  it('opens the best result, but keeps the open one on a refresh', () => {
    expect(selectIndex(hits, null)).toBe(0);
    expect(selectIndex(hits, 3)).toBe(2);
    expect(selectIndex(hits, 99)).toBe(0);
  });

  it('opens nothing without a search, until a document is chosen', () => {
    const tree = [1, 2].map((id) => ({ id, match: null }) as Hit);
    expect(selectIndex(tree, null)).toBe(-1);
    expect(selectIndex(tree, 2)).toBe(1);
    expect(step(-1, 1, 2)).toBe(0);
    expect(step(-1, -1, 2)).toBe(0);
  });

  it('stops at both ends and loads the neighbours ahead', () => {
    expect([step(0, -1, 4), step(3, 1, 4), step(1, 1, 4)]).toEqual([0, 3, 2]);
    expect(neighbours(hits, 0).map((h) => h.id)).toEqual([2]);
    expect(neighbours(hits, 2).map((h) => h.id)).toEqual([4, 2]);
  });
});

describe('date tree', () => {
  const dated = (id: number, year: number, month: number, day = 1) =>
    ({ id, modified: new Date(year, month - 1, day).getTime() }) as Hit;

  it('lists the newest year first and its months from January to December', () => {
    const hits = treeOrder([
      dated(5, 2026, 12),
      dated(4, 2026, 3, 9),
      dated(3, 2026, 3, 2),
      dated(2, 2025, 3),
    ]);
    const tree = byDate(hits).map((year) => [
      year.key,
      year.months.map((month) => [month.key, month.hits.map((h) => [h.hit.id, h.position])]),
    ]);
    expect(tree).toEqual([
      ['2026', [['2026-3', [[3, 0], [4, 1]]], ['2026-12', [[5, 2]]]]],
      ['2025', [['2025-3', [[2, 3]]]]],
    ]);
    expect(byDate([])).toEqual([]);
  });

  it('files an import under the same year and month', () => {
    const modified = new Date(2026, 0, 31, 23, 59).getTime();
    expect(importUrl(modified)).toBe(`/api/import?year=2026&month=1&modified=${modified}`);
  });

  it('names the groups to open for a document', () => {
    const hit = dated(1, 2026, 3);
    const [year] = byDate([hit]);
    expect(dateKeys(hit)).toEqual([year.key, year.months[0].key]);
  });
});

describe('keys', () => {
  const press = (key: string, target: 'search' | 'radio' | 'other', full = false) =>
    keyAction({ key }, { target, full });

  it('leaves the arrows and the slash to the search bar', () => {
    expect(['ArrowLeft', 'ArrowDown', '/'].map((key) => press(key, 'search'))).toEqual([
      null,
      null,
      null,
    ]);
    expect(press('Enter', 'search')).toBe('results');
  });

  it('moves through documents and pages elsewhere', () => {
    const keys = ['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', '/', 'Enter'];
    expect(keys.map((key) => press(key, 'other'))).toEqual([
      'previous',
      'next',
      'up',
      'down',
      'search',
      null,
    ]);
    expect(press('ArrowLeft', 'radio')).toBeNull();
    expect(keyAction({ key: 'ArrowLeft', metaKey: true }, { target: 'other', full: false })).toBeNull();
  });

  it('leaves the full window with Escape and keeps the arrows there', () => {
    expect(press('Escape', 'other', true)).toBe('leave-full');
    expect(press('Escape', 'other')).toBeNull();
    expect(press('ArrowRight', 'other', true)).toBe('next');
    expect(press('/', 'other', true)).toBeNull();
  });
});

describe('late answers', () => {
  it('drops an answer that arrives after a newer question', async () => {
    const waiting: ((value: string) => void)[] = [];
    const ask = latestOnly((_: string) => new Promise<string>((done) => waiting.push(done)));
    const first = ask('a');
    const second = ask('ab');
    waiting[1]('newer');
    waiting[0]('older');
    expect(await second).toBe('newer');
    expect(await first).toBeUndefined();
  });

  it('reports only the failure of the newest question', async () => {
    const failing: ((error: Error) => void)[] = [];
    const ask = latestOnly(() => new Promise<string>((_, fail) => failing.push(fail)));
    const first = ask();
    const second = ask();
    failing[0](new Error('old'));
    failing[1](new Error('new'));
    expect(await first).toBeUndefined();
    await expect(second).rejects.toThrow('new');
  });
});

describe('labels and settings', () => {
  it('shows the file name without its ending', () => {
    expect(title('a.b.PDF')).toBe('a.b');
  });

  it('follows the system unless light or dark was chosen', () => {
    expect([null, 'x', 'light', 'dark'].map(storedTheme)).toEqual([
      'system',
      'system',
      'light',
      'dark',
    ]);
  });
});
