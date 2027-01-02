/** Types and pure helpers for the IMAP email import & credential vault UI. */

export type EmailProvider = 'gmail' | 'icloud' | 'custom';

export const APP_PASSWORD_URLS = {
  gmail: 'https://myaccount.google.com/apppasswords',
  icloud: 'https://account.apple.com/account/manage',
} as const;

export interface VaultStatus {
  initialized: boolean;
  unlocked: boolean;
  auto_lock_hours: number | null;
  expires_in_seconds: number | null;
}

export interface EmailAccount {
  id: number;
  name: string;
  provider: EmailProvider;
  host: string;
  port: number;
  username: string;
  folders: string[] | null;
  lookback_years: number;
  enabled: boolean;
  backfill_done: boolean;
  last_sync_at: string | null;
  last_sync_status: string | null;
  last_sync_error: string | null;
  last_imported_count: number;
  created_at: number;
}

export interface EmailSyncStatus {
  running: boolean;
  last_status: string | null;
  last_run_at: string | null;
  last_trigger: string | null;
  imported: number;
  duplicates: number;
  skipped: number;
  uidvalidity_resets: number;
  errors: string[];
  sync_interval_seconds: number;
}

export interface EmailSettings {
  exclusion_patterns: string[];
  default_exclusion_patterns: string[];
  keep_patterns: string[];
}

export function providerDefaults(provider: EmailProvider): { host: string; port: number } {
  if (provider === 'gmail') return { host: 'imap.gmail.com', port: 993 };
  if (provider === 'icloud') return { host: 'imap.mail.me.com', port: 993 };
  return { host: '', port: 993 };
}

export function parseLines(text: string): string[] {
  const seen = new Set<string>();
  const result: string[] = [];
  for (const raw of text.split(/\r?\n/)) {
    const trimmed = raw.trim();
    if (!trimmed) continue;
    const key = trimmed.toLocaleLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    result.push(trimmed);
  }
  return result;
}

export function formatLines(items: readonly string[] | null | undefined): string {
  return items ? items.join('\n') : '';
}

export function formatAutoLock(
  hours: number | null,
  untilRestartLabel: string,
): string {
  if (hours === null) return untilRestartLabel;
  if (hours % 24 === 0 && hours >= 48) return `${hours}h (${hours / 24}d)`;
  return `${hours}h`;
}
