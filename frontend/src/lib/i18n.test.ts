import { describe, expect, it } from 'vitest';
import { pickLanguage, texts } from './i18n';

it('takes the first of German and English the browser prefers, else English', () => {
  expect(pickLanguage(['de-AT', 'en'])).toBe('de');
  expect(pickLanguage(['en-US', 'de'])).toBe('en');
  expect(pickLanguage(['fr-FR', 'DE'])).toBe('de');
  expect(pickLanguage(['fr-FR'])).toBe('en');
  expect(pickLanguage([])).toBe('en');
});

describe('email sync status formatting', () => {
  it('formats English account imported, syncing, and partial sync messages', () => {
    const email = texts.en.email;
    expect(email.accountImported(142, 0)).toBe('142 imported');
    expect(email.accountImported(142, 95)).toBe('142 imported (+95 last run)');
    expect(email.accountImported(95, 95)).toBe('95 imported');
    expect(email.accountImported(50, 95)).toBe('50 imported');

    expect(email.accountSyncing(null, 0, 0, 12)).toBe('Syncing · 12 imported');
    expect(email.accountSyncing('Archive', 0, 0, 12)).toBe('Syncing (Archive) · 12 imported');
    expect(email.accountSyncing('Archive', 25, 100, 12)).toBe(
      'Syncing (Archive 25/100) · 12 imported',
    );

    expect(email.partialSync(42)).toBe('42 imported (backfill incomplete)');
  });

  it('formats German account imported, syncing, and partial sync messages', () => {
    const email = texts.de.email;
    expect(email.accountImported(142, 0)).toBe('142 importiert');
    expect(email.accountImported(142, 95)).toBe('142 importiert (+95 zuletzt)');
    expect(email.accountImported(95, 95)).toBe('95 importiert');
    expect(email.accountImported(50, 95)).toBe('50 importiert');

    expect(email.accountSyncing(null, 0, 0, 12)).toBe('Synchronisiere · 12 importiert');
    expect(email.accountSyncing('Archive', 0, 0, 12)).toBe(
      'Synchronisiere (Archive) · 12 importiert',
    );
    expect(email.accountSyncing('Archive', 25, 100, 12)).toBe(
      'Synchronisiere (Archive 25/100) · 12 importiert',
    );

    expect(email.partialSync(42)).toBe('42 importiert (Erstabruf unvollständig)');
  });
});
