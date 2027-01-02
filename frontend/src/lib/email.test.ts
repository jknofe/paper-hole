import { describe, expect, it } from 'vitest';
import {
  APP_PASSWORD_URLS,
  MAX_CLIENT_LOGS,
  formatAutoLock,
  formatLines,
  formatLogTime,
  mergeLogEntries,
  parseLines,
  providerDefaults,
  type EmailLogEntry,
} from './email';

describe('email helpers', () => {
  it('returns preset endpoints for each provider', () => {
    expect(providerDefaults('gmail')).toEqual({ host: 'imap.gmail.com', port: 993 });
    expect(providerDefaults('icloud')).toEqual({ host: 'imap.mail.me.com', port: 993 });
    expect(providerDefaults('custom')).toEqual({ host: '', port: 993 });
  });

  it('parses and deduplicates multiline lists', () => {
    expect(parseLines('  INBOX \n\nArchive\ninbox\r\nSent Messages ')).toEqual([
      'INBOX',
      'Archive',
      'Sent Messages',
    ]);
    expect(formatLines(['AGB', 'Terms'])).toBe('AGB\nTerms');
    expect(formatLines(null)).toBe('');
  });

  it('formats auto-lock durations cleanly', () => {
    expect(formatAutoLock(null, 'Until restart')).toBe('Until restart');
    expect(formatAutoLock(24, 'Until restart')).toBe('24h');
    expect(formatAutoLock(72, 'Until restart')).toBe('72h (3d)');
  });

  it('exposes official app-password URLs for Google and Apple', () => {
    expect(APP_PASSWORD_URLS.gmail).toBe('https://myaccount.google.com/apppasswords');
    expect(APP_PASSWORD_URLS.icloud).toBe('https://account.apple.com/account/manage');
  });

  it('merges, deduplicates, resets, and caps live log entries', () => {
    const entry = (seq: number): EmailLogEntry => ({
      seq,
      ts: '2027-01-02T10:30:05.000Z',
      level: 'info',
      message: `line ${seq}`,
    });
    const first = mergeLogEntries([], [entry(1), entry(2)]);
    expect(first.map((e) => e.seq)).toEqual([1, 2]);

    const second = mergeLogEntries(first, [entry(2), entry(3)], 1);
    expect(second.map((e) => e.seq)).toEqual([1, 2, 3]);

    // Drops entries older than oldestSeq (e.g. after clear or ring wrap).
    const reset = mergeLogEntries(second, [entry(10)], 10);
    expect(reset.map((e) => e.seq)).toEqual([10]);

    const many = Array.from({ length: MAX_CLIENT_LOGS + 20 }, (_, i) => entry(i + 1));
    const capped = mergeLogEntries([], many);
    expect(capped).toHaveLength(MAX_CLIENT_LOGS);
    expect(capped[0].seq).toBe(21);
    expect(capped.at(-1)?.seq).toBe(MAX_CLIENT_LOGS + 20);
  });

  it('formats log timestamps as HH:MM:SS', () => {
    const iso = '2027-01-02T10:30:05.000Z';
    const d = new Date(iso);
    const expected = [d.getHours(), d.getMinutes(), d.getSeconds()]
      .map((n) => String(n).padStart(2, '0'))
      .join(':');
    expect(formatLogTime(iso)).toBe(expected);
    expect(formatLogTime('not-a-date')).toBe('');
  });
});
