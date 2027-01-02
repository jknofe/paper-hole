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
  total_imported_count: number;
  has_password: boolean;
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
  current_account_id: number | null;
  current_folder: string | null;
  folder_checked: number;
  folder_total: number;
  errors: string[];
  sync_interval_seconds: number;
}

export interface EmailSettings {
  exclusion_patterns: string[];
  default_exclusion_patterns: string[];
  keep_patterns: string[];
}

export type EmailLogLevel = 'info' | 'ok' | 'warn' | 'error';

export interface EmailLogEntry {
  seq: number;
  ts: string;
  level: EmailLogLevel;
  message: string;
}

export interface EmailLogsResponse {
  entries: EmailLogEntry[];
  next_seq: number;
  oldest_seq: number;
  running: boolean;
}

export const MAX_CLIENT_LOGS = 500;

export function mergeLogEntries(
  existing: readonly EmailLogEntry[],
  incoming: readonly EmailLogEntry[],
  oldestSeq?: number,
): EmailLogEntry[] {
  const base =
    oldestSeq !== undefined ? existing.filter((entry) => entry.seq >= oldestSeq) : [...existing];
  let lastSeq = base.length ? base[base.length - 1].seq : 0;
  for (const entry of incoming) {
    if (entry.seq > lastSeq) {
      base.push(entry);
      lastSeq = entry.seq;
    }
  }
  return base.length > MAX_CLIENT_LOGS ? base.slice(base.length - MAX_CLIENT_LOGS) : base;
}

export function formatLogTime(iso: string): string {
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return iso.slice(11, 19);
  const hh = String(parsed.getHours()).padStart(2, '0');
  const mm = String(parsed.getMinutes()).padStart(2, '0');
  const ss = String(parsed.getSeconds()).padStart(2, '0');
  return `${hh}:${mm}:${ss}`;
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
