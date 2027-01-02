import { describe, expect, it } from 'vitest';
import { APP_PASSWORD_URLS, formatAutoLock, formatLines, parseLines, providerDefaults } from './email';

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
});
