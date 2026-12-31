/** The texts of the interface in German and English. */

const en = {
  locale: 'en-GB',
  noAnswer: 'The server does not answer.',
  rescan: 'Rescan',
  ignored: 'Words under 3 letters are ignored:',
  similar: 'Similar words',
  results: 'Found documents',
  keyDocument: 'document',
  keyScroll: 'scroll',
  keySearch: 'search',
  search: 'Search documents',
  clear: 'Clear search',
  found: (count: number) => `${count} found`,
  appearance: 'Appearance',
  themes: { light: 'Light', system: 'System', dark: 'Dark' },
  previous: 'Previous document',
  next: 'Next document',
  position: (position: number, count: number) => `${position} of ${count}`,
  page: (page: number, pages: number) => `Page ${page} / ${pages}`,
  download: 'Download',
  addToBundle: 'Add to bundle',
  removeFromBundle: 'Remove from bundle',
  bundleDownload: (count: number) => `ZIP (${count})`,
  bundleDownloading: 'Creating ZIP…',
  bundleShow: 'Show bundle',
  bundleClear: 'Clear bundle',
  bundleFailed: 'Could not create ZIP bundle.',
  back: 'Esc back',
  rescanFolder: 'Rescan folder',
  scanning: (done: number, total: number) => (total ? `Scanning ${done} / ${total}` : 'Scanning…'),
  tags: 'Tags',
  addTag: 'Add tag',
  removeTag: (label: string) => `Remove tag ${label}`,
  newTagPlaceholder: 'New tag…',
  tagSuggestions: 'Tag suggestions',
  noTags: 'No tags yet.',
  eaten: (count: number) => `${count} ${count === 1 ? 'doc' : 'docs'} past the event horizon.`,
  noMatch: 'No document matches.',
  noPdf: 'No PDF found in the folder.',
  broken: 'This PDF cannot be opened: it is broken or locked.',
  states: { ok: '', 'no text': 'no text', error: 'error' },
  /** By the error code of /api/scan. */
  scanErrors: {
    failed: 'The scan failed, see the container log.',
    'no folder': 'The PDF folder is not available.',
    folders: 'Some folders could not be read.',
    documents: 'Some documents could not be indexed.',
  },
};

export type Texts = typeof en;
export type ScanError = keyof Texts['scanErrors'];

const de: Texts = {
  locale: 'de-DE',
  noAnswer: 'Der Server antwortet nicht.',
  rescan: 'Neu einlesen',
  ignored: 'Wörter unter 3 Buchstaben werden ignoriert:',
  similar: 'Ähnliche Wörter',
  results: 'Gefundene Dokumente',
  keyDocument: 'Dokument',
  keyScroll: 'blättern',
  keySearch: 'suchen',
  search: 'Dokumente durchsuchen',
  clear: 'Suche löschen',
  found: (count) => `${count} gefunden`,
  appearance: 'Darstellung',
  themes: { light: 'Hell', system: 'System', dark: 'Dunkel' },
  previous: 'Vorheriges Dokument',
  next: 'Nächstes Dokument',
  position: (position, count) => `${position} von ${count}`,
  page: (page, pages) => `Seite ${page} / ${pages}`,
  download: 'Download',
  addToBundle: 'Zum Paket hinzufügen',
  removeFromBundle: 'Aus Paket entfernen',
  bundleDownload: (count) => `ZIP (${count})`,
  bundleDownloading: 'Erstelle ZIP…',
  bundleShow: 'Paket anzeigen',
  bundleClear: 'Paket leeren',
  bundleFailed: 'ZIP-Paket konnte nicht erstellt werden.',
  back: 'Esc zurück',
  rescanFolder: 'Ordner neu einlesen',
  scanning: (done, total) => (total ? `Lese ein ${done} / ${total}` : 'Lese ein…'),
  tags: 'Tags',
  addTag: 'Tag hinzufügen',
  removeTag: (label) => `Tag ${label} entfernen`,
  newTagPlaceholder: 'Neuer Tag…',
  tagSuggestions: 'Tag-Vorschläge',
  noTags: 'Noch keine Tags.',
  eaten: (count) => `${count} ${count === 1 ? 'Dokument' : 'Dokumente'} hinter dem Ereignishorizont.`,
  noMatch: 'Kein passendes Dokument.',
  noPdf: 'Keine PDF im Ordner gefunden.',
  broken: 'Diese PDF lässt sich nicht öffnen: Sie ist beschädigt oder gesperrt.',
  states: { ok: '', 'no text': 'kein Text', error: 'Fehler' },
  scanErrors: {
    failed: 'Das Einlesen ist fehlgeschlagen, siehe Container-Log.',
    'no folder': 'Der PDF-Ordner ist nicht verfügbar.',
    folders: 'Einige Ordner konnten nicht gelesen werden.',
    documents: 'Einige Dokumente konnten nicht eingelesen werden.',
  },
};

/** German or English, whichever the browser prefers; English for all others. */
export function pickLanguage(preferred: readonly string[]): 'de' | 'en' {
  for (const tag of preferred) {
    const language = tag.toLowerCase().split('-')[0];
    if (language === 'de' || language === 'en') return language;
  }
  return 'en';
}

export const language = pickLanguage(navigator.languages ?? []);
export const t: Texts = { de, en }[language];

const dates = new Intl.DateTimeFormat(t.locale, { day: 'numeric', month: 'short', year: 'numeric' });
const months = new Intl.DateTimeFormat(t.locale, { month: 'long' });

export function date(milliseconds: number): string {
  return dates.format(milliseconds);
}

export function monthName(milliseconds: number): string {
  return months.format(milliseconds);
}
