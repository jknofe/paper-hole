<script lang="ts">
  import { tick, untrack } from 'svelte';
  import Icon from './Icon.svelte';
  import {
    APP_PASSWORD_URLS,
    formatAutoLock,
    formatLines,
    formatLogTime,
    mergeLogEntries,
    parseLines,
    providerDefaults,
    type EmailAccount,
    type EmailLogEntry,
    type EmailLogsResponse,
    type EmailProvider,
    type EmailSettings,
    type EmailSyncStatus,
    type VaultStatus,
  } from './email';
  import { t } from './i18n';
  import type { ModalSection } from './sidebar';

  interface Props {
    open: boolean;
    section?: ModalSection;
    onclose: () => void;
    onsynced: () => void;
    onvaultchange: (unlocked: boolean) => void;
    onsyncstate?: (running: boolean, error: string | null) => void;
  }

  let {
    open,
    section = 'mail',
    onclose,
    onsynced,
    onvaultchange,
    onsyncstate,
  }: Props = $props();

  let activeSection = $state<ModalSection>('mail');

  $effect(() => {
    if (open) {
      activeSection = section;
    }
  });

  $effect(() => {
    if (syncStatus) {
      onsyncstate?.(
        syncStatus.running,
        syncStatus.errors.length ? syncStatus.errors[0] : null,
      );
    }
  });

  const closeIcon = 'm4 4 8 8M12 4l-8 8';
  const lockOptions: (number | null)[] = [null, 24, 72, 168];

  let vault = $state<VaultStatus>({
    initialized: false,
    unlocked: false,
    auto_lock_hours: null,
    expires_in_seconds: null,
  });
  let accounts = $state.raw<EmailAccount[]>([]);
  let syncStatus = $state<EmailSyncStatus | null>(null);
  let settings = $state<EmailSettings | null>(null);
  let patternsText = $state('');
  let logs = $state.raw<EmailLogEntry[]>([]);
  let lastLogSeq = $state(0);
  let followLog = $state(true);
  let logEl: HTMLDivElement | undefined = $state.raw();

  let setupPassword = $state('');
  let setupAutoLock = $state<number | null>(null);
  let unlockPassword = $state('');
  let rotateOpen = $state(false);
  let currentPassword = $state('');
  let newPassword = $state('');

  let provider = $state<EmailProvider>('gmail');
  let host = $state(providerDefaults('gmail').host);
  let port = $state(providerDefaults('gmail').port);
  let accountName = $state('');
  let username = $state('');
  let appPassword = $state('');
  let lookbackYears = $state(2);
  let customFoldersText = $state('');

  let editingId = $state<number | null>(null);
  let editProvider = $state<EmailProvider>('gmail');
  let editName = $state('');
  let editHost = $state('');
  let editPort = $state(993);
  let editUsername = $state('');
  let editPassword = $state('');
  let editLookbackYears = $state(2);
  let editFoldersText = $state('');

  let busy = $state(false);
  let notice = $state('');
  let error = $state('');
  let logPoll: ReturnType<typeof setTimeout> | undefined;
  let pollToken = 0;

  async function api<T>(url: string, init?: RequestInit): Promise<T> {
    const response = await fetch(url, init);
    if (!response.ok) {
      let detail = t.email.requestFailed;
      try {
        const data = (await response.json()) as { detail?: string };
        if (response.status === 401) detail = t.email.invalidPassword;
        else if (data.detail === 'vault_locked') detail = t.email.vaultLockedStatus;
        else if (data.detail) detail = data.detail;
      } catch {
        // Use fallback error text.
      }
      throw new Error(detail);
    }
    return response.json() as Promise<T>;
  }

  async function scrollLogToBottom(): Promise<void> {
    if (!followLog) return;
    await tick();
    if (logEl) logEl.scrollTop = logEl.scrollHeight;
  }

  function handleLogScroll(): void {
    if (!logEl) return;
    const distance = logEl.scrollHeight - logEl.scrollTop - logEl.clientHeight;
    followLog = distance <= 24;
  }

  function toggleFollowLog(): void {
    followLog = !followLog;
    if (followLog) void scrollLogToBottom();
  }

  async function fetchLogs(token: number): Promise<void> {
    let res = await api<EmailLogsResponse>(`/api/email/logs?after=${lastLogSeq}`);
    if (token !== pollToken || !open) return;
    if (res.next_seq < lastLogSeq) {
      // Backend restarted and its in-memory sequence counter reset to 0.
      logs = [];
      lastLogSeq = 0;
      res = await api<EmailLogsResponse>('/api/email/logs?after=0');
      if (token !== pollToken || !open) return;
    }
    const hadNew = res.entries.length > 0;
    const cleared = res.oldest_seq > lastLogSeq && lastLogSeq > 0 && res.entries.length === 0;
    if (hadNew || cleared) {
      logs = mergeLogEntries(logs, res.entries, res.oldest_seq);
    }
    if (res.next_seq > lastLogSeq) lastLogSeq = res.next_seq;
    const wasRunning = Boolean(syncStatus?.running);
    if (res.running !== wasRunning || res.running) {
      const nextSync = await api<EmailSyncStatus>('/api/email/sync');
      if (token !== pollToken || !open) return;
      const nextAccounts = await api<{ accounts: EmailAccount[] }>('/api/email/accounts');
      if (token !== pollToken || !open) return;
      syncStatus = nextSync;
      accounts = nextAccounts.accounts;
      if ((wasRunning || res.running) && !nextSync.running) {
        onsynced();
      }
    }
    if (hadNew) void scrollLogToBottom();
  }

  function scheduleLogPoll(token: number, running: boolean): void {
    clearTimeout(logPoll);
    if (!open || token !== pollToken) return;
    logPoll = setTimeout(() => {
      void (async () => {
        try {
          await fetchLogs(token);
        } catch {
          // Keep polling on transient errors while modal is open.
        }
        if (open && token === pollToken) {
          scheduleLogPoll(token, Boolean(syncStatus?.running));
        }
      })();
    }, running ? 750 : 2500);
  }

  async function clearLogs(): Promise<void> {
    const token = ++pollToken;
    clearTimeout(logPoll);
    try {
      const res = await api<{ cleared: boolean; next_seq: number }>('/api/email/logs', {
        method: 'DELETE',
      });
      if (token !== pollToken || !open) return;
      logs = [];
      lastLogSeq = res.next_seq;
    } catch (err) {
      if (token === pollToken && open) {
        error = err instanceof Error ? err.message : t.email.requestFailed;
      }
    } finally {
      if (token === pollToken && open) {
        scheduleLogPoll(token, Boolean(syncStatus?.running));
      }
    }
  }

  async function refreshAll(): Promise<void> {
    const token = pollToken;
    try {
      const [nextVault, nextAccounts, nextSync, nextSettings, initialLogs] = await Promise.all([
        api<VaultStatus>('/api/email/vault'),
        api<{ accounts: EmailAccount[] }>('/api/email/accounts'),
        api<EmailSyncStatus>('/api/email/sync'),
        api<EmailSettings>('/api/email/settings'),
        api<EmailLogsResponse>(`/api/email/logs?after=${lastLogSeq}`),
      ]);
      if (token !== pollToken || !open) return;
      let nextLogs = initialLogs;
      if (nextLogs.next_seq < lastLogSeq) {
        logs = [];
        lastLogSeq = 0;
        nextLogs = await api<EmailLogsResponse>('/api/email/logs?after=0');
        if (token !== pollToken || !open) return;
      }
      vault = nextVault;
      onvaultchange(nextVault.unlocked);
      accounts = nextAccounts.accounts;
      syncStatus = nextSync;
      settings = nextSettings;
      patternsText = formatLines(nextSettings.exclusion_patterns);
      logs = mergeLogEntries(logs, nextLogs.entries, nextLogs.oldest_seq);
      if (nextLogs.next_seq > lastLogSeq) lastLogSeq = nextLogs.next_seq;
      void scrollLogToBottom();
      scheduleLogPoll(token, nextSync.running);
    } catch (err) {
      error = err instanceof Error ? err.message : t.email.requestFailed;
    }
  }

  $effect(() => {
    if (open) {
      error = '';
      notice = '';
      pollToken += 1;
      untrack(() => void refreshAll());
    } else {
      pollToken += 1;
      clearTimeout(logPoll);
      setupPassword = '';
      unlockPassword = '';
      currentPassword = '';
      newPassword = '';
      appPassword = '';
      editPassword = '';
      editingId = null;
      rotateOpen = false;
    }
    return () => clearTimeout(logPoll);
  });

  function selectProvider(next: EmailProvider): void {
    provider = next;
    const defaults = providerDefaults(next);
    host = defaults.host;
    port = defaults.port;
  }

  async function handleSetup(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    error = '';
    notice = '';
    if (setupPassword.length < 8) {
      error = t.email.passwordTooShort;
      return;
    }
    busy = true;
    try {
      vault = await api<VaultStatus>('/api/email/vault/setup', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          master_password: setupPassword,
          auto_lock_hours: setupAutoLock,
        }),
      });
      setupPassword = '';
      onvaultchange(vault.unlocked);
    } catch (err) {
      error = err instanceof Error ? err.message : t.email.requestFailed;
    } finally {
      busy = false;
    }
  }

  async function handleUnlock(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    error = '';
    notice = '';
    busy = true;
    try {
      vault = await api<VaultStatus>('/api/email/vault/unlock', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ master_password: unlockPassword }),
      });
      unlockPassword = '';
      onvaultchange(vault.unlocked);
    } catch (err) {
      error = err instanceof Error ? err.message : t.email.requestFailed;
    } finally {
      busy = false;
    }
  }

  async function handleLock(): Promise<void> {
    error = '';
    notice = '';
    busy = true;
    try {
      vault = await api<VaultStatus>('/api/email/vault/lock', { method: 'POST' });
      rotateOpen = false;
      currentPassword = '';
      newPassword = '';
      editingId = null;
      editPassword = '';
      onvaultchange(vault.unlocked);
    } catch (err) {
      error = err instanceof Error ? err.message : t.email.requestFailed;
    } finally {
      busy = false;
    }
  }

  async function handleResetVault(): Promise<void> {
    if (!window.confirm(t.email.confirmResetVault)) return;
    error = '';
    notice = '';
    busy = true;
    try {
      vault = await api<VaultStatus>('/api/email/vault/reset', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ confirm: true }),
      });
      setupPassword = '';
      unlockPassword = '';
      currentPassword = '';
      newPassword = '';
      appPassword = '';
      editPassword = '';
      editingId = null;
      rotateOpen = false;
      onvaultchange(false);
      notice = t.email.resetVaultSuccess;
      await refreshAll();
    } catch (err) {
      error = err instanceof Error ? err.message : t.email.requestFailed;
    } finally {
      busy = false;
    }
  }

  function startEdit(acc: EmailAccount): void {
    editingId = acc.id;
    editProvider = acc.provider;
    editName = acc.name;
    editHost = acc.host;
    editPort = acc.port;
    editUsername = acc.username;
    editPassword = '';
    editLookbackYears = acc.lookback_years;
    editFoldersText = formatLines(acc.folders);
    error = '';
    notice = '';
  }

  function cancelEdit(): void {
    editingId = null;
    editPassword = '';
  }

  function selectEditProvider(next: EmailProvider): void {
    editProvider = next;
    const defaults = providerDefaults(next);
    editHost = defaults.host;
    editPort = defaults.port;
  }

  async function testEditConnection(acc: EmailAccount): Promise<void> {
    error = '';
    notice = '';
    busy = true;
    try {
      const folders = parseLines(editFoldersText);
      if (editPassword) {
        const res = await api<{ ok: boolean; folder_count: number }>('/api/email/accounts/test', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            provider: editProvider,
            host: editHost,
            port: Number(editPort),
            username: editUsername,
            password: editPassword,
            folders: folders.length ? folders : null,
          }),
        });
        notice = t.email.testOk(res.folder_count);
      } else if (acc.has_password) {
        const res = await api<{ ok: boolean; folder_count: number }>(
          `/api/email/accounts/${acc.id}/test`,
          {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              provider: editProvider,
              host: editHost,
              port: Number(editPort),
              username: editUsername,
              folders: folders.length ? folders : null,
            }),
          },
        );
        notice = t.email.testOk(res.folder_count);
      }
    } catch (err) {
      error = err instanceof Error ? err.message : t.email.requestFailed;
    } finally {
      busy = false;
      void fetchLogs(pollToken).catch(() => {});
    }
  }

  async function handleSaveEdit(event: SubmitEvent, acc: EmailAccount): Promise<void> {
    event.preventDefault();
    error = '';
    notice = '';
    busy = true;
    try {
      const folders = parseLines(editFoldersText);
      await api<EmailAccount>(`/api/email/accounts/${acc.id}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          name: editName,
          provider: editProvider,
          host: editHost,
          port: Number(editPort),
          username: editUsername,
          password: editPassword || null,
          folders,
          lookback_years: Number(editLookbackYears),
        }),
      });
      editPassword = '';
      editingId = null;
      notice = t.email.accountSaved;
      await refreshAll();
    } catch (err) {
      error = err instanceof Error ? err.message : t.email.requestFailed;
    } finally {
      busy = false;
    }
  }

  async function handleAutoLockChange(value: string): Promise<void> {
    error = '';
    notice = '';
    const hours = value === '' ? null : Number(value);
    try {
      vault = await api<VaultStatus>('/api/email/vault/config', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ auto_lock_hours: hours }),
      });
    } catch (err) {
      error = err instanceof Error ? err.message : t.email.requestFailed;
    }
  }

  async function handleRotate(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    error = '';
    notice = '';
    if (newPassword.length < 8) {
      error = t.email.passwordTooShort;
      return;
    }
    busy = true;
    try {
      vault = await api<VaultStatus>('/api/email/vault/rotate', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          current_password: currentPassword,
          new_password: newPassword,
        }),
      });
      currentPassword = '';
      newPassword = '';
      rotateOpen = false;
      notice = t.email.rotateSuccess;
    } catch (err) {
      error = err instanceof Error ? err.message : t.email.requestFailed;
    } finally {
      busy = false;
    }
  }

  async function testDraftConnection(): Promise<void> {
    error = '';
    notice = '';
    busy = true;
    try {
      const folders = parseLines(customFoldersText);
      const res = await api<{ ok: boolean; folder_count: number }>('/api/email/accounts/test', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          provider,
          host,
          port: Number(port),
          username,
          password: appPassword,
          folders: folders.length ? folders : null,
        }),
      });
      notice = t.email.testOk(res.folder_count);
    } catch (err) {
      error = err instanceof Error ? err.message : t.email.requestFailed;
    } finally {
      busy = false;
      void fetchLogs(pollToken).catch(() => {});
    }
  }

  async function handleAddAccount(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    error = '';
    notice = '';
    busy = true;
    try {
      const folders = parseLines(customFoldersText);
      await api<EmailAccount>('/api/email/accounts', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          name: accountName,
          provider,
          host,
          port: Number(port),
          username,
          password: appPassword,
          folders: folders.length ? folders : null,
          lookback_years: Number(lookbackYears),
          enabled: true,
          trigger_backfill: true,
        }),
      });
      accountName = '';
      username = '';
      appPassword = '';
      customFoldersText = '';
      await refreshAll();
    } catch (err) {
      error = err instanceof Error ? err.message : t.email.requestFailed;
    } finally {
      busy = false;
    }
  }

  async function testSavedAccount(id: number): Promise<void> {
    error = '';
    notice = '';
    busy = true;
    try {
      const res = await api<{ ok: boolean; folder_count: number }>(`/api/email/accounts/${id}/test`, {
        method: 'POST',
      });
      notice = t.email.testOk(res.folder_count);
    } catch (err) {
      error = err instanceof Error ? err.message : t.email.requestFailed;
    } finally {
      busy = false;
      void fetchLogs(pollToken).catch(() => {});
    }
  }

  async function triggerSync(accountId: number | null): Promise<void> {
    error = '';
    notice = '';
    const token = ++pollToken;
    clearTimeout(logPoll);
    try {
      const nextSync = await api<EmailSyncStatus>('/api/email/sync', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ account_id: accountId }),
      });
      if (token !== pollToken || !open) return;
      syncStatus = nextSync;
      void fetchLogs(token).catch(() => {});
      scheduleLogPoll(token, true);
    } catch (err) {
      if (token === pollToken && open) {
        error = err instanceof Error ? err.message : t.email.requestFailed;
        scheduleLogPoll(token, Boolean(syncStatus?.running));
      }
    }
  }

  async function deleteAccount(id: number): Promise<void> {
    if (!window.confirm(t.email.confirmDelete)) return;
    error = '';
    notice = '';
    try {
      await api(`/api/email/accounts/${id}`, { method: 'DELETE' });
      if (editingId === id) cancelEdit();
      await refreshAll();
    } catch (err) {
      error = err instanceof Error ? err.message : t.email.requestFailed;
    }
  }

  async function saveSettings(): Promise<void> {
    error = '';
    notice = '';
    try {
      settings = await api<EmailSettings>('/api/email/settings', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ exclusion_patterns: parseLines(patternsText) }),
      });
      patternsText = formatLines(settings.exclusion_patterns);
      notice = t.email.settingsSaved;
    } catch (err) {
      error = err instanceof Error ? err.message : t.email.requestFailed;
    }
  }

  function resetPatterns(): void {
    if (settings) patternsText = formatLines(settings.default_exclusion_patterns);
  }
</script>

{#if open}
  <div class="modal-backdrop" role="presentation" onclick={(e) => e.target === e.currentTarget && onclose()}>
    <div class="modal" role="dialog" aria-modal="true" aria-labelledby="email-modal-title">
      <div class="modal-head">
        <div class="modal-head-left">
          <h2 id="email-modal-title">{activeSection === 'vault' ? t.email.vault : t.email.title}</h2>
          <div class="modal-tabs" role="tablist" aria-label={t.email.title}>
            <button
              type="button"
              role="tab"
              aria-selected={activeSection === 'mail'}
              class={['modal-tab', { active: activeSection === 'mail' }]}
              onclick={() => (activeSection = 'mail')}
            >
              {t.actions.tabMail}
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={activeSection === 'vault'}
              class={['modal-tab', { active: activeSection === 'vault' }]}
              onclick={() => (activeSection = 'vault')}
            >
              {t.actions.tabVault}
            </button>
          </div>
        </div>
        <button type="button" class="round" aria-label={t.email.close} onclick={onclose}>
          <Icon path={closeIcon} />
        </button>
      </div>

      <div class="modal-body">
        {#if error}<p class="modal-alert error" role="alert">{error}</p>{/if}
        {#if notice}<p class="modal-alert ok" role="status">{notice}</p>{/if}

        {#if activeSection === 'vault'}
        <div class="modal-card">
          <div class="modal-row-between">
            <h3>{t.email.vault}</h3>
            <span class={['vault-badge', { unlocked: vault.unlocked }]}>
              {vault.unlocked ? t.email.vaultUnlocked : t.email.vaultLocked}
            </span>
          </div>

          {#if !vault.initialized}
            <p class="modal-hint">{t.email.vaultSetupHint}</p>
            <form class="modal-form" onsubmit={handleSetup}>
              <input
                type="text"
                name="username"
                value="paperhole-vault"
                autocomplete="username"
                class="sr-only"
                aria-hidden="true"
                tabindex="-1"
                readonly
              />
              <label>
                <span>{t.email.masterPassword}</span>
                <input
                  type="password"
                  name="password"
                  autocomplete="new-password"
                  minlength="8"
                  required
                  bind:value={setupPassword}
                />
              </label>
              <label>
                <span>{t.email.autoLock}</span>
                <select bind:value={setupAutoLock}>
                  {#each lockOptions as opt (opt ?? 'none')}
                    <option value={opt}>{formatAutoLock(opt, t.email.untilRestart)}</option>
                  {/each}
                </select>
              </label>
              <div class="modal-actions">
                <button type="submit" class="button primary" disabled={busy}>
                  {t.email.setupVault}
                </button>
              </div>
            </form>
          {:else if !vault.unlocked}
            <p class="modal-hint">{t.email.vaultLockedHint}</p>
            <form class="modal-form" onsubmit={handleUnlock}>
              <input
                type="text"
                name="username"
                value="paperhole-vault"
                autocomplete="username"
                class="sr-only"
                aria-hidden="true"
                tabindex="-1"
                readonly
              />
              <label>
                <span>{t.email.masterPassword}</span>
                <input
                  type="password"
                  name="password"
                  autocomplete="current-password"
                  required
                  bind:value={unlockPassword}
                />
              </label>
              <div class="modal-actions">
                <button
                  type="button"
                  class="button danger"
                  disabled={busy}
                  onclick={() => void handleResetVault()}
                >
                  {t.email.resetVault}
                </button>
                <button type="submit" class="button primary" disabled={busy}>
                  {t.email.unlock}
                </button>
              </div>
            </form>
          {:else}
            <div class="modal-inline">
              <label class="inline-select">
                <span>{t.email.autoLock}</span>
                <select
                  value={vault.auto_lock_hours === null ? '' : String(vault.auto_lock_hours)}
                  onchange={(e) => void handleAutoLockChange((e.currentTarget as HTMLSelectElement).value)}
                >
                  {#each lockOptions as opt (opt ?? 'none')}
                    <option value={opt === null ? '' : String(opt)}>
                      {formatAutoLock(opt, t.email.untilRestart)}
                    </option>
                  {/each}
                </select>
              </label>
              <button type="button" class="button" onclick={() => (rotateOpen = !rotateOpen)}>
                {t.email.rotateTitle}
              </button>
              <button type="button" class="button" disabled={busy} onclick={() => void handleLock()}>
                {t.email.lock}
              </button>
            </div>

            {#if rotateOpen}
              <form class="modal-form nested" onsubmit={handleRotate}>
                <input
                  type="text"
                  name="username"
                  value="paperhole-vault"
                  autocomplete="username"
                  class="sr-only"
                  aria-hidden="true"
                  tabindex="-1"
                  readonly
                />
                <label>
                  <span>{t.email.currentPassword}</span>
                  <input
                    type="password"
                    name="current-password"
                    autocomplete="current-password"
                    required
                    bind:value={currentPassword}
                  />
                </label>
                <label>
                  <span>{t.email.newPassword}</span>
                  <input
                    type="password"
                    name="new-password"
                    autocomplete="new-password"
                    minlength="8"
                    required
                    bind:value={newPassword}
                  />
                </label>
                <div class="modal-actions">
                  <button type="submit" class="button primary" disabled={busy}>
                    {t.email.rotateAction}
                  </button>
                </div>
              </form>
            {/if}
          {/if}
        </div>
        {/if}

        {#if activeSection === 'mail'}
        {#if !vault.unlocked}
          <div class="modal-alert warn modal-row-between">
            <span>{t.email.vaultLockedHint}</span>
            <button type="button" class="button" onclick={() => (activeSection = 'vault')}>
              {t.actions.unlockVault}
            </button>
          </div>
        {/if}
        <div class="modal-card">
          <div class="modal-row-between">
            <h3>{t.email.accounts}</h3>
            <button
              type="button"
              class="button"
              disabled={!vault.unlocked || Boolean(syncStatus?.running) || !accounts.some((a) => a.has_password)}
              onclick={() => void triggerSync(null)}
            >
              {syncStatus?.running ? t.email.syncing : t.email.syncNow}
            </button>
          </div>

          {#if syncStatus?.last_status === 'vault_locked'}
            <p class="modal-hint">{t.email.vaultLockedStatus}</p>
          {:else if syncStatus && (syncStatus.running || syncStatus.last_status)}
            <p class="modal-hint">
              {t.email.syncSummary(syncStatus.imported, syncStatus.duplicates, syncStatus.skipped)}
            </p>
            {#if syncStatus.errors.length}
              <p class="modal-alert error" role="alert">{syncStatus.errors.join(' · ')}</p>
            {/if}
          {/if}

          {#if accounts.length}
            <ul class="account-list">
              {#each accounts as acc (acc.id)}
                <li class="account-item">
                  <div class="account-info">
                    <strong>{acc.name}</strong>
                    <span class="account-meta">
                      {t.email.providers[acc.provider]} · {acc.username}
                    </span>
                    <span
                      class={[
                        'account-meta',
                        {
                          'status-warn': !acc.has_password || acc.last_sync_status === 'password_missing',
                          'status-active':
                            acc.has_password &&
                            acc.last_sync_status !== 'password_missing' &&
                            Boolean(syncStatus?.running && syncStatus.current_account_id === acc.id),
                        },
                      ]}
                    >
                      {#if !acc.has_password || acc.last_sync_status === 'password_missing'}
                        {t.email.passwordMissing}
                      {:else if syncStatus?.running && syncStatus.current_account_id === acc.id}
                        {t.email.accountSyncing(
                          syncStatus.current_folder,
                          syncStatus.folder_checked,
                          syncStatus.folder_total,
                          acc.total_imported_count,
                        )}
                      {:else if acc.last_sync_status === 'vault_locked'}
                        {t.email.vaultLockedStatus}{acc.total_imported_count ? ` · ${t.email.accountImported(acc.total_imported_count, 0)}` : ''}
                      {:else if acc.last_sync_at}
                        {acc.last_sync_status} · {t.email.accountImported(acc.total_imported_count, acc.last_imported_count)}{acc.last_sync_error ? ` · ${acc.last_sync_error}` : ''}
                      {:else if acc.total_imported_count > 0}
                        {t.email.partialSync(acc.total_imported_count)}
                      {:else}
                        {t.email.neverSynced}
                      {/if}
                    </span>
                  </div>
                  <div class="account-actions">
                    <button
                      type="button"
                      class="button"
                      disabled={!vault.unlocked || busy}
                      onclick={() => (editingId === acc.id ? cancelEdit() : startEdit(acc))}
                    >
                      {editingId === acc.id ? t.email.cancelEdit : t.email.editAccount}
                    </button>
                    <button
                      type="button"
                      class="button"
                      disabled={!vault.unlocked || !acc.has_password || busy}
                      onclick={() => void testSavedAccount(acc.id)}
                    >
                      {t.email.testConnection}
                    </button>
                    <button
                      type="button"
                      class="button"
                      disabled={!vault.unlocked || !acc.has_password || Boolean(syncStatus?.running)}
                      onclick={() => void triggerSync(acc.id)}
                    >
                      {t.email.syncNow}
                    </button>
                    <button
                      type="button"
                      class="button danger"
                      onclick={() => void deleteAccount(acc.id)}
                    >
                      {t.email.deleteAccount}
                    </button>
                  </div>
                  {#if editingId === acc.id && vault.unlocked}
                    <form
                      class="modal-form nested account-edit-form"
                      onsubmit={(e) => void handleSaveEdit(e, acc)}
                    >
                      <div class="modal-grid">
                        <label>
                          <span>{t.email.provider}</span>
                          <select
                            value={editProvider}
                            onchange={(e) => selectEditProvider((e.currentTarget as HTMLSelectElement).value as EmailProvider)}
                          >
                            <option value="gmail">{t.email.providers.gmail}</option>
                            <option value="icloud">{t.email.providers.icloud}</option>
                            <option value="custom">{t.email.providers.custom}</option>
                          </select>
                        </label>
                        <label>
                          <span>{t.email.accountName}</span>
                          <input type="text" bind:value={editName} />
                        </label>
                        <label>
                          <span>{t.email.host}</span>
                          <input type="text" required bind:value={editHost} />
                        </label>
                        <label>
                          <span>{t.email.port}</span>
                          <input type="number" min="1" max="65535" required bind:value={editPort} />
                        </label>
                        <label>
                          <span>{t.email.username}</span>
                          <input type="text" required autocomplete="off" bind:value={editUsername} />
                        </label>
                        <div class="modal-field">
                          <label for="edit-app-password-{acc.id}">{t.email.appPassword}</label>
                          <input
                            id="edit-app-password-{acc.id}"
                            type="password"
                            required={!acc.has_password}
                            placeholder={acc.has_password ? t.email.keepExistingPassword : t.email.enterNewAppPassword}
                            autocomplete="off"
                            bind:value={editPassword}
                          />
                          <span class="field-links">
                            {t.email.createAppPassword}
                            <a
                              href={APP_PASSWORD_URLS.gmail}
                              target="_blank"
                              rel="noopener noreferrer"
                              class={{ active: editProvider === 'gmail' }}
                              title={t.email.googleAppPassword}
                            >Google ↗</a>
                            ·
                            <a
                              href={APP_PASSWORD_URLS.icloud}
                              target="_blank"
                              rel="noopener noreferrer"
                              class={{ active: editProvider === 'icloud' }}
                              title={t.email.appleAppPassword}
                            >Apple ↗</a>
                          </span>
                        </div>
                        <label>
                          <span>{t.email.lookbackYears}</span>
                          <input type="number" min="1" max="20" required bind:value={editLookbackYears} />
                        </label>
                      </div>
                      <label>
                        <span>{t.email.customFolders}</span>
                        <textarea rows="2" bind:value={editFoldersText}></textarea>
                      </label>
                      <div class="modal-actions">
                        <button
                          type="button"
                          class="button"
                          disabled={busy || (!editPassword && !acc.has_password) || !editUsername || !editHost}
                          onclick={() => void testEditConnection(acc)}
                        >
                          {t.email.testConnection}
                        </button>
                        <button type="button" class="button" disabled={busy} onclick={cancelEdit}>
                          {t.email.cancelEdit}
                        </button>
                        <button type="submit" class="button primary" disabled={busy}>
                          {t.email.saveAccount}
                        </button>
                      </div>
                    </form>
                  {/if}
                </li>
              {/each}
            </ul>
          {:else}
            <p class="modal-hint">{t.email.noAccounts}</p>
          {/if}

          {#if vault.unlocked}
            <details class="modal-details">
              <summary>{t.email.addAccount}</summary>
              <form class="modal-form nested" onsubmit={handleAddAccount}>
                <div class="modal-grid">
                  <label>
                    <span>{t.email.provider}</span>
                    <select
                      value={provider}
                      onchange={(e) => selectProvider((e.currentTarget as HTMLSelectElement).value as EmailProvider)}
                    >
                      <option value="gmail">{t.email.providers.gmail}</option>
                      <option value="icloud">{t.email.providers.icloud}</option>
                      <option value="custom">{t.email.providers.custom}</option>
                    </select>
                  </label>
                  <label>
                    <span>{t.email.accountName}</span>
                    <input type="text" bind:value={accountName} />
                  </label>
                  <label>
                    <span>{t.email.host}</span>
                    <input type="text" required bind:value={host} />
                  </label>
                  <label>
                    <span>{t.email.port}</span>
                    <input type="number" min="1" max="65535" required bind:value={port} />
                  </label>
                  <label>
                    <span>{t.email.username}</span>
                    <input type="text" required autocomplete="off" bind:value={username} />
                  </label>
                  <div class="modal-field">
                    <label for="email-app-password">{t.email.appPassword}</label>
                    <input
                      id="email-app-password"
                      type="password"
                      required
                      autocomplete="off"
                      bind:value={appPassword}
                    />
                    <span class="field-links">
                      {t.email.createAppPassword}
                      <a
                        href={APP_PASSWORD_URLS.gmail}
                        target="_blank"
                        rel="noopener noreferrer"
                        class={{ active: provider === 'gmail' }}
                        title={t.email.googleAppPassword}
                      >Google ↗</a>
                      ·
                      <a
                        href={APP_PASSWORD_URLS.icloud}
                        target="_blank"
                        rel="noopener noreferrer"
                        class={{ active: provider === 'icloud' }}
                        title={t.email.appleAppPassword}
                      >Apple ↗</a>
                    </span>
                  </div>
                  <label>
                    <span>{t.email.lookbackYears}</span>
                    <input type="number" min="1" max="20" required bind:value={lookbackYears} />
                  </label>
                </div>
                <label>
                  <span>{t.email.customFolders}</span>
                  <textarea rows="2" bind:value={customFoldersText}></textarea>
                </label>
                <div class="modal-actions">
                  <button
                    type="button"
                    class="button"
                    disabled={busy || !username || !appPassword || !host}
                    onclick={() => void testDraftConnection()}
                  >
                    {t.email.testConnection}
                  </button>
                  <button type="submit" class="button primary" disabled={busy}>
                    {t.email.addAndBackfill}
                  </button>
                </div>
              </form>
            </details>
          {/if}
        </div>

        <div class="modal-card">
          <div class="modal-row-between">
            <h3 class="log-heading">
              {#if syncStatus?.running}<span class="live-dot" aria-hidden="true"></span>{/if}
              {t.email.logTitle}
            </h3>
            <div class="account-actions">
              <button
                type="button"
                class={['button', 'log-btn', { active: followLog }]}
                aria-pressed={followLog}
                onclick={toggleFollowLog}
              >
                {t.email.logFollow}
              </button>
              <button
                type="button"
                class="button log-btn"
                disabled={!logs.length}
                onclick={() => void clearLogs()}
              >
                {t.email.logClear}
              </button>
            </div>
          </div>
          <div
            class="sync-log"
            role="log"
            aria-live="polite"
            bind:this={logEl}
            onscroll={handleLogScroll}
          >
            {#if logs.length}
              {#each logs as entry (entry.seq)}
                <div class="sync-log-line log-{entry.level}">
                  <span class="log-ts">{formatLogTime(entry.ts)}</span>
                  <span class="log-msg">{entry.message}</span>
                </div>
              {/each}
            {:else}
              <p class="sync-log-empty">{t.email.logEmpty}</p>
            {/if}
          </div>
        </div>

        <details class="modal-card modal-details">
          <summary>{t.email.exclusionsTitle}</summary>
          <p class="modal-hint">
            {t.email.exclusionsHint}
            {#if settings?.keep_patterns.length}
              <strong>{t.email.keepNote}</strong> {settings.keep_patterns.join(', ')}
            {/if}
          </p>
          <textarea rows="6" bind:value={patternsText}></textarea>
          <div class="modal-actions">
            <button type="button" class="button" onclick={resetPatterns}>
              {t.email.resetDefaults}
            </button>
            <button type="button" class="button primary" onclick={() => void saveSettings()}>
              {t.email.saveSettings}
            </button>
          </div>
        </details>
        {/if}
      </div>
    </div>
  </div>
{/if}
