/** Pure session state helpers for collecting documents into a ZIP bundle. */

export interface BundleItem {
  id: number;
  name: string;
}

export function inBundle(items: readonly BundleItem[], id: number): boolean {
  return items.some((item) => item.id === id);
}

export function toggleBundle(items: readonly BundleItem[], item: BundleItem): BundleItem[] {
  if (inBundle(items, item.id)) {
    return items.filter((entry) => entry.id !== item.id);
  }
  return [...items, item];
}

export function removeFromBundle(items: readonly BundleItem[], id: number): BundleItem[] {
  return items.filter((entry) => entry.id !== id);
}

export function bundleIds(items: readonly BundleItem[]): number[] {
  return items.map((item) => item.id);
}
