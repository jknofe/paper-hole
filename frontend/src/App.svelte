<script lang="ts">
  import { onMount, tick, untrack } from 'svelte';
  import BlackHole from './lib/BlackHole.svelte';
  import { nextSeed } from './lib/black-hole';
  import {
    bundleIds,
    inBundle,
    removeFromBundle,
    toggleBundle,
    type BundleItem,
  } from './lib/bundle';
  import Icon from './lib/Icon.svelte';
  import EmailModal from './lib/EmailModal.svelte';
  import { date, language, monthName, t, type ScanError } from './lib/i18n';
  import {
    byDate,
    dateKeys,
    fileUrl,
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
    type Hit,
    type Results,
    type Theme,
  } from './lib/logic';
  import { Preview, type ViewState } from './lib/pdf';
  import { deriveSpinnerView, type ModalSection } from './lib/sidebar';
  import {
    activeSlashToken,
    applySlashTag,
    extractQueryTags,
    matchingTags,
    tagColorClass,
    tagLabel,
    tagLabelBySlug,
    toggleTagInQuery,
    type TagInfo,
  } from './lib/tags';

  const TYPING_PAUSE = 150;
  const IDLE_POLL = 15_000;
  const icons = {
    search: 'M7 2.4a4.6 4.6 0 1 0 0 9.2 4.6 4.6 0 0 0 0-9.2ZM10.5 10.5l3.6 3.6',
    clear: 'm4 4 8 8M12 4l-8 8',
    rescan: 'M13.5 8a5.5 5.5 0 1 1-1.7-4M13.6 1.8v2.9h-2.9',
    previous: 'M10 3 5 8l5 5',
    next: 'm6 3 5 5-5 5',
    plus: 'M8 3.2v9.6M3.2 8h9.6',
    check: 'm3.2 8.4 3.1 3.1 6.5-6.8',
    chevron: 'm4 6 4 4 4-4',
    download: 'M8 2v8M4.8 7 8 10.2 11.2 7M2.8 13.5h10.4',
    upload: 'M8 12.8V3.4M4.4 7 8 3.4 11.6 7M3.2 13.8h9.6',
    mail: 'M2.4 4.2h11.2a1 1 0 0 1 1 1v5.6a1 1 0 0 1-1 1H2.4a1 1 0 0 1-1-1V5.2a1 1 0 0 1 1-1Zm0 .5L8 8.6l5.6-3.9',
    lockClosed: 'M4.8 7V5.2a3.2 3.2 0 0 1 6.4 0V7M3.8 7h8.4a1 1 0 0 1 1 1v4.6a1 1 0 0 1-1 1H3.8a1 1 0 0 1-1-1V8a1 1 0 0 1 1-1Z',
    lockOpen: 'M4.8 7V5.2a3.2 3.2 0 0 1 6.1-.9M3.8 7h8.4a1 1 0 0 1 1 1v4.6a1 1 0 0 1-1 1H3.8a1 1 0 0 1-1-1V8a1 1 0 0 1 1-1Z',
  };
  const themes: [Theme, string][] = [
    [
      'light',
      'M8 5.2a2.8 2.8 0 1 0 0 5.6 2.8 2.8 0 0 0 0-5.6ZM8 1.5v1.3M8 13.2v1.3M1.5 8h1.3M13.2 8h1.3M3.4 3.4l.9.9M11.7 11.7l.9.9M3.4 12.6l.9-.9M11.7 4.3l.9-.9',
    ],
    ['system', 'M3.2 2.8h9.6a1.4 1.4 0 0 1 1.4 1.4v5.6a1.4 1.4 0 0 1-1.4 1.4H3.2a1.4 1.4 0 0 1-1.4-1.4V4.2a1.4 1.4 0 0 1 1.4-1.4ZM5.8 13.8h4.4'],
    ['dark', 'M13.4 9.6A5.8 5.8 0 0 1 6.4 2.6a5.8 5.8 0 1 0 7 7z'],
  ];

  let query = $state('');
  let hits = $state.raw<Hit[]>([]);
  let ignored = $state.raw<string[]>([]);
  let similarWords = $state.raw<string[]>([]);
  let activeTags = $state.raw<string[]>([]);
  let allTags = $state.raw<TagInfo[]>([]);
  let index = $state(0);
  let loaded = $state(false);
  let failure = $state('');
  let full = $state(false);
  let searchFocused = $state(false);
  let searchCursor = $state(0);
  let tagMenuDismissed = $state(false);
  let tagMenuIndex = $state(0);
  let tagPickerOpen = $state(false);
  let customTag = $state('');
  let bundle = $state.raw<BundleItem[]>([]);
  let bundleOpen = $state(false);
  let bundling = $state(false);
  let bundleError = $state('');
  let emailOpen = $state(false);
  let modalSection = $state<ModalSection>('mail');
  let vaultUnlocked = $state(false);
  let emailSyncRunning = $state(false);
  let emailSyncError = $state<string | null>(null);
  let uploading = $state(false);
  let uploadDone = $state(0);
  let uploadTotal = $state(0);
  let uploadNote = $state('');
  let uploadError = $state('');
  let uploadNoteTimer: ReturnType<typeof setTimeout> | undefined;
  let scan = $state({
    running: false,
    done: 0,
    total: 0,
    error: null as ScanError | null,
    finished: 0,
    revision: 0,
  });
  let view = $state<ViewState>({ page: 0, pages: 0, failed: false });
  let theme = $state(storedTheme(localStorage.getItem('theme')));
  let holeSeed = $state(nextSeed(0));

  let search: HTMLInputElement;
  let uploadInput: HTMLInputElement;
  let list: HTMLDivElement;
  let pages: HTMLDivElement;
  let preview: Preview | undefined = $state.raw();

  const current = $derived<Hit | null>(hits[index] ?? null);
  const showSpace = $derived(!current && !failure);
  const parts = $derived(splitSimilar(hits));
  // Without a search or tag filter there is no percentage: the list is a tree by date.
  const isTree = $derived(activeTags.length === 0 && hits[0]?.match === null);
  const years = $derived(isTree ? byDate(hits) : []);
  const slashToken = $derived(searchFocused ? activeSlashToken(query, searchCursor) : null);
  const usedInQuery = $derived(extractQueryTags(query, slashToken));
  const tagSuggestions = $derived(
    slashToken && !tagMenuDismissed ? matchingTags(allTags, slashToken.prefix, language, usedInQuery) : [],
  );
  const tagMenuOpen = $derived(tagSuggestions.length > 0);
  const availableToAdd = $derived(
    current ? allTags.filter((tag) => !current.tags.includes(tag.slug)) : [],
  );
  const spinnerView = $derived(
    deriveSpinnerView({
      uploading,
      uploadDone,
      uploadTotal,
      uploadError,
      scanRunning: scan.running,
      scanDone: scan.done,
      scanTotal: scan.total,
      scanError: scan.error,
      emailRunning: emailSyncRunning,
      emailError: emailSyncError,
    }),
  );
  const statusLabel = $derived.by(() => {
    if (spinnerView.kind === 'upload') return t.actions.uploading(uploadDone, uploadTotal);
    if (spinnerView.kind === 'scan') return t.scanning(scan.done, scan.total);
    if (spinnerView.kind === 'email') return t.actions.statusEmailSync;
    if (spinnerView.kind === 'error') {
      const detail =
        uploadError || (scan.error ? t.scanErrors[scan.error] : '') || emailSyncError || '';
      return t.actions.statusError(detail);
    }
    return t.actions.statusIdle;
  });
  /** Which years and months of the tree are open, by key. */
  const open = $state<Record<string, boolean>>({});

  $effect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem('theme', theme);
  });

  $effect(() => {
    const hit = current;
    const ahead = neighbours(hits, index);
    const shown = preview;
    untrack(() => void shown?.show(hit, ahead));
    tagPickerOpen = false;
    customTag = '';
    if (hit) for (const key of dateKeys(hit)) open[key] = true;
    void tick().then(() =>
      list.querySelector('[aria-current]')?.scrollIntoView({ block: 'nearest' }),
    );
  });

  $effect(() => {
    preview?.setFull(full);
  });

  async function json<T>(url: string, init?: RequestInit): Promise<T> {
    const response = await fetch(url, init);
    if (!response.ok) throw new Error(`${response.status}`);
    return response.json();
  }

  const fetchResults = latestOnly((text: string) =>
    json<Results>(`/api/documents?q=${encodeURIComponent(text)}`),
  );

  /** The search whose results are listed; a refresh of it keeps the open document. */
  let listed: string | null = null;

  async function loadTags(): Promise<void> {
    try {
      const answer = await json<{ tags: TagInfo[] }>('/api/tags');
      allTags = answer.tags;
    } catch {
      // Tag suggestions are optional if the server is momentarily unavailable.
    }
  }

  async function load(): Promise<void> {
    const asked = query;
    try {
      const answer = await fetchResults(asked);
      if (!answer) return;
      const tree = answer.tags.length === 0 && answer.results[0]?.match === null;
      const ordered = tree ? treeOrder(answer.results) : answer.results;
      index = selectIndex(ordered, asked === listed ? (current?.id ?? null) : null, !tree);
      listed = asked;
      hits = ordered;
      activeTags = answer.tags;
      // The full window has no way out without a document.
      if (!ordered[index]) full = false;
      ignored = answer.ignored;
      similarWords = answer.similar;
      loaded = true;
      failure = '';
    } catch {
      failure = t.noAnswer;
      hits = [];
    }
  }

  let typing: ReturnType<typeof setTimeout> | undefined;
  function syncCursor(): void {
    searchCursor = search?.selectionStart ?? query.length;
  }

  function typed(): void {
    syncCursor();
    tagMenuDismissed = false;
    tagMenuIndex = 0;
    clearTimeout(typing);
    typing = setTimeout(() => void load(), TYPING_PAUSE);
  }

  function chooseSuggestedTag(tag: TagInfo): void {
    if (!slashToken) return;
    const next = applySlashTag(query, slashToken, tag.slug);
    query = next.value;
    searchCursor = next.cursor;
    tagMenuDismissed = true;
    tagMenuIndex = 0;
    clearTimeout(typing);
    void load();
    void tick().then(() => {
      search.focus();
      search.setSelectionRange(next.cursor, next.cursor);
    });
  }

  function toggleTagFilter(slug: string): void {
    query = toggleTagInQuery(query, slug);
    searchCursor = query.length;
    tagMenuDismissed = true;
    clearTimeout(typing);
    void load();
  }

  function applyDocTags(docId: number, tags: string[]): void {
    hits = hits.map((hit) => (hit.id === docId ? { ...hit, tags } : hit));
  }

  async function addDocTag(docId: number, raw: string): Promise<void> {
    const trimmed = raw.trim();
    if (!trimmed) return;
    const response = await fetch(`/api/documents/${docId}/tags`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ tag: trimmed }),
    }).catch(() => null);
    if (!response?.ok) return;
    const answer = (await response.json()) as { tags: string[] };
    applyDocTags(docId, answer.tags);
    customTag = '';
    tagPickerOpen = false;
    void loadTags();
  }

  async function removeDocTag(docId: number, slug: string): Promise<void> {
    const response = await fetch(
      `/api/documents/${docId}/tags/${encodeURIComponent(slug)}`,
      { method: 'DELETE' },
    ).catch(() => null);
    if (!response?.ok) return;
    const answer = (await response.json()) as { tags: string[] };
    applyDocTags(docId, answer.tags);
    void loadTags();
  }

  function toggleBundleHit(hit: Hit): void {
    bundle = toggleBundle(bundle, { id: hit.id, name: hit.name });
    bundleError = '';
    if (!bundle.length) bundleOpen = false;
  }

  function dropFromBundle(id: number): void {
    bundle = removeFromBundle(bundle, id);
    bundleError = '';
    if (!bundle.length) bundleOpen = false;
  }

  function clearBundle(): void {
    bundle = [];
    bundleOpen = false;
    bundleError = '';
  }

  async function downloadBundle(): Promise<void> {
    if (!bundle.length || bundling) return;
    bundling = true;
    bundleError = '';
    try {
      const response = await fetch('/api/bundle', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ids: bundleIds(bundle) }),
      });
      if (!response.ok) throw new Error(`${response.status}`);
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = 'paper-hole-bundle.zip';
      document.body.appendChild(link);
      link.click();
      link.remove();
      // Safari/WebKit reads blob: download URLs asynchronously after click().
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch {
      bundleError = t.bundleFailed;
      bundleOpen = true;
    } finally {
      bundling = false;
    }
  }

  function clearSearch(): void {
    query = '';
    searchCursor = 0;
    tagMenuDismissed = true;
    search.focus();
    typed();
  }

  function openEmailModal(section: ModalSection): void {
    modalSection = section;
    emailOpen = true;
    bundleOpen = false;
    tagPickerOpen = false;
  }

  function handleSpinnerClick(): void {
    if (spinnerView.action === 'open-mail') {
      openEmailModal('mail');
    } else if (spinnerView.action === 'rescan') {
      uploadError = '';
      void poll('POST');
    }
  }

  async function handleUploadFiles(event: Event): Promise<void> {
    const input = event.currentTarget as HTMLInputElement;
    const files = Array.from(input.files ?? []);
    if (!files.length || uploading) return;
    input.value = '';
    clearTimeout(uploadNoteTimer);
    uploading = true;
    uploadDone = 0;
    uploadTotal = files.length;
    uploadNote = '';
    uploadError = '';
    let imported = 0;
    let duplicates = 0;
    let rejected = 0;
    try {
      for (const file of files) {
        const response = await fetch(
          `/api/documents/upload?filename=${encodeURIComponent(file.name)}&modified=${file.lastModified}`,
          {
            method: 'POST',
            headers: { 'Content-Type': file.type || 'application/pdf' },
            body: file,
          },
        );
        if (!response.ok) throw new Error(`${response.status}`);
        const res = (await response.json()) as {
          imported: number;
          duplicates: number;
          rejected: number;
        };
        imported += res.imported;
        duplicates += res.duplicates;
        rejected += res.rejected;
        uploadDone += 1;
      }
      uploadNote = t.actions.uploadDone(imported, duplicates, rejected);
      uploadNoteTimer = setTimeout(() => {
        uploadNote = '';
      }, 6000);
    } catch {
      uploadError = t.actions.uploadFailed;
    } finally {
      uploading = false;
      if (imported > 0) {
        await load();
        void loadTags();
        void poll('GET');
      }
    }
  }

  let polling: ReturnType<typeof setTimeout> | undefined;
  let pollId = 0;
  let mounted = true;
  async function poll(method: 'GET' | 'POST' = 'GET'): Promise<void> {
    clearTimeout(polling);
    const mine = ++pollId;
    try {
      const before = scan.revision;
      const next = await json<typeof scan>('/api/scan', { method });
      if (mine !== pollId) return;
      scan = next;
      if (next.revision !== before || failure === t.noAnswer) {
        await load();
        void loadTags();
      }
      if (method === 'GET') {
        const [nextEmail, nextVault] = await Promise.all([
          json<{ running: boolean; errors: string[] }>('/api/email/sync').catch(() => null),
          json<{ unlocked: boolean }>('/api/email/vault').catch(() => null),
        ]);
        if (mine !== pollId) return;
        if (nextVault) vaultUnlocked = nextVault.unlocked;
        if (nextEmail) {
          const wasEmailRunning = emailSyncRunning;
          emailSyncRunning = nextEmail.running;
          emailSyncError = nextEmail.errors.length ? nextEmail.errors[0] : null;
          if (wasEmailRunning && !nextEmail.running) {
            await load();
            void loadTags();
          }
        }
      }
    } catch {
      if (mine !== pollId) return;
      failure = t.noAnswer;
    }
    if (mine === pollId && mounted) {
      polling = setTimeout(
        () => void poll(),
        scan.running ? 500 : emailSyncRunning ? 2000 : IDLE_POLL,
      );
    }
  }

  function select(position: number): void {
    index = position;
    list.focus();
  }

  function move(by: number): void {
    index = step(index, by, hits.length);
  }

  function enterFull(position: number): void {
    select(position);
    full = true;
  }

  function keydown(event: KeyboardEvent): void {
    const target = event.target;
    if (target === search && tagMenuOpen) {
      if (event.key === 'ArrowDown') {
        event.preventDefault();
        tagMenuIndex = (tagMenuIndex + 1) % tagSuggestions.length;
        return;
      }
      if (event.key === 'ArrowUp') {
        event.preventDefault();
        tagMenuIndex = (tagMenuIndex - 1 + tagSuggestions.length) % tagSuggestions.length;
        return;
      }
      if (event.key === 'Enter' || event.key === 'Tab') {
        event.preventDefault();
        chooseSuggestedTag(tagSuggestions[Math.min(tagMenuIndex, tagSuggestions.length - 1)]);
        return;
      }
      if (event.key === 'Escape') {
        event.preventDefault();
        tagMenuDismissed = true;
        return;
      }
    }
    if (tagPickerOpen && event.key === 'Escape') {
      event.preventDefault();
      tagPickerOpen = false;
      return;
    }
    if (emailOpen) {
      if (event.key === 'Escape') {
        event.preventDefault();
        emailOpen = false;
      }
      return;
    }
    if (bundleOpen && event.key === 'Escape') {
      event.preventDefault();
      bundleOpen = false;
      return;
    }
    if (target instanceof HTMLInputElement && target !== search && target.type !== 'radio') {
      return;
    }
    const action = keyAction(event, {
      target:
        target === search
          ? 'search'
          : target instanceof HTMLInputElement && target.type === 'radio'
            ? 'radio'
            : 'other',
      full,
    });
    if (!action) return;
    event.preventDefault();
    if (action === 'previous') move(-1);
    else if (action === 'next') move(1);
    else if (action === 'up') preview?.scroll(-120);
    else if (action === 'down') preview?.scroll(120);
    else if (action === 'results') list.focus();
    else if (action === 'leave-full') full = false;
    else {
      search.focus();
      search.select();
    }
  }

  onMount(() => {
    document.documentElement.lang = language;
    preview = new Preview(pages, (state) => Object.assign(view, state));
    search.focus();
    void load();
    void loadTags();
    void poll();
    return () => {
      mounted = false;
      pollId += 1;
      clearTimeout(polling);
      clearTimeout(typing);
      clearTimeout(uploadNoteTimer);
      preview?.destroy();
    };
  });
</script>

<svelte:window onkeydown={keydown} />

{#snippet row(hit: Hit, position: number)}
  <li class="hit-row">
    <button
      type="button"
      class="hit {matchClass(hit.match)}"
      aria-current={position === index ? 'true' : undefined}
      data-id={hit.id}
      onclick={() => select(position)}
      ondblclick={() => enterFull(position)}
    >
      <span class="thumb">
        {#if hit.state !== 'error'}
          <img
            src="/api/documents/{hit.id}/thumb?v={hit.version}"
            alt=""
            loading="lazy"
            onerror={(event) => (event.currentTarget as HTMLImageElement).remove()}
          />
        {/if}
      </span>
      <span class="info">
        <span class="title">{title(hit.name)}</span>
        <span class="date">{date(hit.modified)}</span>
        {#if hit.tags.length}
          <span class="hit-tags">
            {#each hit.tags.slice(0, 3) as slug (slug)}
              <span class="tag-pill {tagColorClass(slug, allTags)}">
                {tagLabelBySlug(slug, allTags, language)}
              </span>
            {/each}
            {#if hit.tags.length > 3}
              <span class="tag-pill t-slate">+{hit.tags.length - 3}</span>
            {/if}
          </span>
        {/if}
        {#if hit.state !== 'ok'}<span class="state">{t.states[hit.state]}</span>{/if}
      </span>
      {#if hit.match !== null}<span class="match">{hit.match}%</span>{/if}
    </button>
    <button
      type="button"
      class={['bundle-toggle', { active: inBundle(bundle, hit.id) }]}
      title={inBundle(bundle, hit.id) ? t.removeFromBundle : t.addToBundle}
      aria-label={inBundle(bundle, hit.id) ? t.removeFromBundle : t.addToBundle}
      aria-pressed={inBundle(bundle, hit.id)}
      onclick={() => toggleBundleHit(hit)}
    >
      <Icon path={inBundle(bundle, hit.id) ? icons.check : icons.plus} />
    </button>
  </li>
{/snippet}

{#if showSpace}
  <BlackHole seed={holeSeed} onreseed={() => (holeSeed = nextSeed(holeSeed))} />
{/if}

<div class={['left', { away: full }]}>
  <nav class="results" aria-label={t.results}>
    <div class="top">
      <div class="name">
        <img src="/icon.svg" alt="" />
        PaperHole
      </div>
    </div>
    {#if scan.error}<p class="note" role="alert">{t.scanErrors[scan.error]}</p>{/if}
    {#if uploadError}<p class="note note-error" role="alert">{uploadError}</p>{/if}
    {#if uploadNote}<p class="note" role="status">{uploadNote}</p>{/if}
    {#if ignored.length}
      <p class="note" role="status">{t.ignored} {ignored.join(', ')}</p>
    {/if}
    <div class="list" tabindex="-1" bind:this={list}>
      {#each years as year (year.key)}
        <details class="year" bind:open={open[year.key]}>
          <summary><Icon path={icons.next} />{year.key}</summary>
          {#each year.months as month (month.key)}
            <details class="month" bind:open={open[month.key]}>
              <summary><Icon path={icons.next} />{monthName(month.hits[0].hit.modified)}</summary>
              <ol>
                {#each month.hits as { hit, position } (hit.id)}{@render row(hit, position)}{/each}
              </ol>
            </details>
          {/each}
        </details>
      {:else}
        <ol>
          {#each parts[0] as hit, position (hit.id)}{@render row(hit, position)}{/each}
        </ol>
      {/each}
      {#if parts[1].length}
        <p class="similar">{t.similar}<b>{similarWords.join(', ')}</b></p>
        <ol>
          {#each parts[1] as hit, position (hit.id)}{@render row(hit, parts[0].length + position)}{/each}
        </ol>
      {/if}
    </div>
    <div class="keys">
      <span><kbd>←→</kbd>{t.keyDocument}</span><span><kbd>↑↓</kbd>{t.keyScroll}</span><span><kbd>/</kbd>{t.keySearch}</span>
    </div>
  </nav>
  <div class="action-bar" role="toolbar" aria-label={t.actions.bar}>
    <input
      type="file"
      accept=".pdf,application/pdf"
      multiple
      class="sr-only"
      tabindex="-1"
      aria-hidden="true"
      bind:this={uploadInput}
      onchange={(event) => void handleUploadFiles(event)}
    />
    <button
      class="button action-btn"
      type="button"
      title={uploading ? t.actions.uploading(uploadDone, uploadTotal) : t.actions.upload}
      aria-label={uploading ? t.actions.uploading(uploadDone, uploadTotal) : t.actions.upload}
      disabled={uploading}
      onclick={() => uploadInput.click()}
    >
      <Icon path={icons.upload} />
    </button>
    <button
      class={['button', 'action-btn', { busy: emailSyncRunning }]}
      type="button"
      title={t.actions.mail}
      aria-label={t.actions.mail}
      onclick={() => openEmailModal('mail')}
    >
      <Icon path={icons.mail} />
    </button>
    <button
      class={['button', 'action-btn', { unlocked: vaultUnlocked }]}
      type="button"
      title={vaultUnlocked ? t.actions.vaultUnlocked : t.actions.vaultLocked}
      aria-label={vaultUnlocked ? t.actions.vaultUnlocked : t.actions.vaultLocked}
      onclick={() => openEmailModal('vault')}
    >
      <Icon path={vaultUnlocked ? icons.lockOpen : icons.lockClosed} />
    </button>
    <button
      class={[
        'button',
        'action-btn',
        'status-btn',
        { spinning: spinnerView.state === 'busy', warn: spinnerView.state === 'error' },
      ]}
      type="button"
      title={statusLabel}
      aria-label={statusLabel}
      aria-busy={spinnerView.state === 'busy'}
      disabled={spinnerView.action === 'none'}
      onclick={handleSpinnerClick}
    >
      <Icon path={icons.rescan} />
      <span class="sr-only" role="status">{statusLabel}</span>
    </button>
  </div>
</div>

<main class={['viewer', { full }]}>
  <header class="glass">
    <div class={['toolbar', { away: full }]}>
      <div class="search">
        <Icon path={icons.search} />
        <input
          type="text"
          role="combobox"
          aria-label={t.search}
          aria-autocomplete="list"
          aria-expanded={tagMenuOpen}
          aria-controls="tag-suggestions"
          spellcheck="false"
          autocomplete="off"
          maxlength="200"
          bind:this={search}
          bind:value={query}
          oninput={typed}
          onfocus={() => {
            searchFocused = true;
            syncCursor();
          }}
          onblur={() => {
            searchFocused = false;
          }}
          onclick={syncCursor}
          onkeyup={(event) => {
            if (event.key === 'ArrowLeft' || event.key === 'ArrowRight' || event.key === 'Home' || event.key === 'End') {
              syncCursor();
            }
          }}
        />
        <span class="found" role="status">{loaded ? t.found(hits.length) : ''}</span>
        {#if query}
          <button class="round" type="button" aria-label={t.clear} onclick={clearSearch}>
            <Icon path={icons.clear} />
          </button>
        {/if}
        {#if tagMenuOpen}
          <ul id="tag-suggestions" class="tag-menu" role="listbox" aria-label={t.tagSuggestions}>
            {#each tagSuggestions as tag, i (tag.slug)}
              <li role="option" aria-selected={i === tagMenuIndex}>
                <button
                  type="button"
                  class={['tag-option', { active: i === tagMenuIndex }]}
                  onmousedown={(event) => {
                    event.preventDefault();
                    chooseSuggestedTag(tag);
                  }}
                >
                  <span class="tag-dot {tagColorClass(tag.slug, allTags)}"></span>
                  <span class="tag-slug">/{tag.slug}</span>
                  {#if tagLabel(tag, language).toLowerCase() !== tag.slug}
                    <span class="tag-desc">{tagLabel(tag, language)}</span>
                  {/if}
                  <span class="tag-count">{tag.count}</span>
                </button>
              </li>
            {/each}
          </ul>
        {/if}
      </div>
      <div class="tools">
        {#if bundle.length}
          <div class="bundle-wrap">
            <div class="bundle-group">
              <button
                class="button bundle-dl"
                type="button"
                disabled={bundling}
                onclick={() => void downloadBundle()}
              >
                <Icon path={icons.download} />
                {bundling ? t.bundleDownloading : t.bundleDownload(bundle.length)}
              </button>
              <button
                class="button bundle-caret"
                type="button"
                title={t.bundleShow}
                aria-label={t.bundleShow}
                aria-expanded={bundleOpen}
                onclick={() => {
                  bundleOpen = !bundleOpen;
                  if (bundleOpen) tagPickerOpen = false;
                }}
              >
                <Icon path={icons.chevron} />
              </button>
            </div>
            {#if bundleOpen}
              <div class="bundle-popover">
                {#if bundleError}<p class="note" role="alert">{bundleError}</p>{/if}
                <ul class="bundle-list">
                  {#each bundle as item (item.id)}
                    <li>
                      <span class="bundle-name">{title(item.name)}</span>
                      <button
                        type="button"
                        class="bundle-x"
                        aria-label={t.removeFromBundle}
                        onclick={() => dropFromBundle(item.id)}
                      >
                        ×
                      </button>
                    </li>
                  {/each}
                </ul>
                <button type="button" class="bundle-clear" onclick={clearBundle}>
                  {t.bundleClear}
                </button>
              </div>
            {/if}
          </div>
        {/if}
        <fieldset class="theme" aria-label={t.appearance}>
          {#each themes as [value, path] (value)}
            <label title={t.themes[value]}>
              <input type="radio" name="theme" aria-label={t.themes[value]} {value} bind:group={theme} />
              <Icon {path} />
            </label>
          {/each}
        </fieldset>
      </div>
    </div>
    {#if current}
      <div class="bar {matchClass(current.match)}">
        <h1>{title(current.name)}</h1>
        {#if current.match !== null}<span class="match">{current.match}%</span>{/if}
        <span class="date">{date(current.modified)}</span>
        <div class="side">
          <span class="step">
            <button class="round" type="button" aria-label={t.previous} onclick={() => move(-1)}>
              <Icon path={icons.previous} />
            </button>
            {t.position(index + 1, hits.length)}
            <button class="round" type="button" aria-label={t.next} onclick={() => move(1)}>
              <Icon path={icons.next} />
            </button>
          </span>
          {#if view.pages}<span>{t.page(view.page, view.pages)}</span>{/if}
          <button
            type="button"
            class={['round', 'bundle-toggle', { active: inBundle(bundle, current.id) }]}
            title={inBundle(bundle, current.id) ? t.removeFromBundle : t.addToBundle}
            aria-label={inBundle(bundle, current.id) ? t.removeFromBundle : t.addToBundle}
            aria-pressed={inBundle(bundle, current.id)}
            onclick={() => toggleBundleHit(current)}
          >
            <Icon path={inBundle(bundle, current.id) ? icons.check : icons.plus} />
          </button>
          <a class="button" href="{fileUrl(current)}&download=1" download>
            <Icon path={icons.download} />{t.download}
          </a>
          {#if full}
            <button class="button" type="button" onclick={() => (full = false)}>{t.back}</button>
          {/if}
        </div>
      </div>
      <div class="tag-bar" aria-label={t.tags}>
        {#each current.tags as slug (slug)}
          <span class="tag-chip {tagColorClass(slug, allTags)}">
            <button type="button" class="tag-chip-label" onclick={() => toggleTagFilter(slug)}>
              {tagLabelBySlug(slug, allTags, language)}
            </button>
            <button
              type="button"
              class="tag-chip-x"
              aria-label={t.removeTag(tagLabelBySlug(slug, allTags, language))}
              onclick={() => void removeDocTag(current.id, slug)}
            >
              ×
            </button>
          </span>
        {/each}
        <div class="tag-add-wrap">
          <button
            type="button"
            class="tag-add"
            title={t.addTag}
            aria-label={t.addTag}
            aria-expanded={tagPickerOpen}
            onclick={() => {
              tagPickerOpen = !tagPickerOpen;
              if (tagPickerOpen) {
                tagMenuDismissed = true;
                bundleOpen = false;
              }
            }}
          >
            <Icon path={icons.plus} />
          </button>
          {#if tagPickerOpen}
            <div class="tag-popover">
              <form
                onsubmit={(event) => {
                  event.preventDefault();
                  void addDocTag(current.id, customTag);
                }}
              >
                <input
                  type="text"
                  placeholder={t.newTagPlaceholder}
                  aria-label={t.newTagPlaceholder}
                  maxlength="40"
                  bind:value={customTag}
                />
              </form>
              {#if availableToAdd.length}
                <div class="tag-popover-list">
                  {#each availableToAdd as tag (tag.slug)}
                    <button
                      type="button"
                      class="tag-option"
                      onclick={() => void addDocTag(current.id, tag.slug)}
                    >
                      <span class="tag-dot {tagColorClass(tag.slug, allTags)}"></span>
                      <span class="tag-slug">{tagLabel(tag, language)}</span>
                      <span class="tag-count">{tag.count}</span>
                    </button>
                  {/each}
                </div>
              {:else if !current.tags.length}
                <p class="note">{t.noTags}</p>
              {/if}
            </div>
          {/if}
        </div>
      </div>
    {/if}
  </header>

  <div class="pages {matchClass(current?.match ?? null)}" bind:this={pages}>
    <div class="pdfViewer"></div>
  </div>

  {#if failure}
    <p class="empty" role="alert">{failure}</p>
  {:else if hits.length && !current}
    <p class="empty eaten">{t.eaten(hits.length)}</p>
  {:else if loaded && !current}
    <p class="empty">{query.trim() ? t.noMatch : t.noPdf}</p>
  {:else if current && view.failed}
    <p class="empty">{t.broken}</p>
  {/if}

  {#if full && current}
    <button class="side-button left" type="button" aria-label={t.previous} onclick={() => move(-1)}>
      <Icon path={icons.previous} />
    </button>
    <button class="side-button right" type="button" aria-label={t.next} onclick={() => move(1)}>
      <Icon path={icons.next} />
    </button>
  {/if}
</main>

<EmailModal
  open={emailOpen}
  section={modalSection}
  onclose={() => (emailOpen = false)}
  onsynced={() => void poll('GET')}
  onvaultchange={(unlocked) => (vaultUnlocked = unlocked)}
  onsyncstate={(running, err) => {
    emailSyncRunning = running;
    emailSyncError = err;
  }}
/>
