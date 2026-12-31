import { describe, expect, it } from 'vitest';
import {
  bundleIds,
  inBundle,
  removeFromBundle,
  toggleBundle,
  type BundleItem,
} from './bundle';

const a: BundleItem = { id: 1, name: 'one.pdf' };
const b: BundleItem = { id: 2, name: 'two.pdf' };
const c: BundleItem = { id: 3, name: 'three.pdf' };

describe('bundle selection helpers', () => {
  it('adds items in order and removes them when toggled again', () => {
    let items: BundleItem[] = [];
    items = toggleBundle(items, a);
    items = toggleBundle(items, b);
    items = toggleBundle(items, c);
    expect(bundleIds(items)).toEqual([1, 2, 3]);
    expect(inBundle(items, 2)).toBe(true);
    expect(inBundle(items, 99)).toBe(false);

    items = toggleBundle(items, b);
    expect(bundleIds(items)).toEqual([1, 3]);
    expect(inBundle(items, 2)).toBe(false);
  });

  it('removes a single item by id without mutating the original array', () => {
    const initial = [a, b, c];
    const next = removeFromBundle(initial, 1);
    expect(bundleIds(next)).toEqual([2, 3]);
    expect(bundleIds(initial)).toEqual([1, 2, 3]);
    expect(bundleIds(removeFromBundle(initial, 999))).toEqual([1, 2, 3]);
  });
});
