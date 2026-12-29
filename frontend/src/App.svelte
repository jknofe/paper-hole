<script lang="ts">
  import { onMount, tick, untrack } from 'svelte';
  import Icon from './lib/Icon.svelte';
  import {
    date,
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
    type Hit,
    type Results,
    type Theme,
  } from './lib/logic';
  import { Preview, type ViewState } from './lib/pdf';

  const TYPING_PAUSE = 150;
  const icons = {
    search: 'M7 2.4a4.6 4.6 0 1 0 0 9.2 4.6 4.6 0 0 0 0-9.2ZM10.5 10.5l3.6 3.6',
    clear: 'm4 4 8 8M12 4l-8 8',
    rescan: 'M13.5 8a5.5 5.5 0 1 1-1.7-4M13.6 1.8v2.9h-2.9',
    previous: 'M10 3 5 8l5 5',
    next: 'm6 3 5 5-5 5',
    download: 'M8 2v8M4.8 7 8 10.2 11.2 7M2.8 13.5h10.4',
  };
  const themes: [Theme, string, string][] = [
    [
      'light',
      'Light',
      'M8 5.2a2.8 2.8 0 1 0 0 5.6 2.8 2.8 0 0 0 0-5.6ZM8 1.5v1.3M8 13.2v1.3M1.5 8h1.3M13.2 8h1.3M3.4 3.4l.9.9M11.7 11.7l.9.9M3.4 12.6l.9-.9M11.7 4.3l.9-.9',
    ],
    ['system', 'System', 'M3.2 2.8h9.6a1.4 1.4 0 0 1 1.4 1.4v5.6a1.4 1.4 0 0 1-1.4 1.4H3.2a1.4 1.4 0 0 1-1.4-1.4V4.2a1.4 1.4 0 0 1 1.4-1.4ZM5.8 13.8h4.4'],
    ['dark', 'Dark', 'M13.4 9.6A5.8 5.8 0 0 1 6.4 2.6a5.8 5.8 0 1 0 7 7z'],
  ];

  let query = $state('');
  let hits = $state.raw<Hit[]>([]);
  let ignored = $state.raw<string[]>([]);
  let similarWords = $state.raw<string[]>([]);
  let index = $state(0);
  let loaded = $state(false);
  let failure = $state('');
  let full = $state(false);
  let scan = $state({ running: false, done: 0, total: 0, error: null as string | null, finished: 0 });
  let view = $state<ViewState>({ page: 0, pages: 0, failed: false });
  let theme = $state(storedTheme(localStorage.getItem('theme')));

  let search: HTMLInputElement;
  let list: HTMLDivElement;
  let pages: HTMLDivElement;
  let preview: Preview | undefined = $state.raw();

  const current = $derived<Hit | null>(hits[index] ?? null);
  const parts = $derived(splitSimilar(hits));

  $effect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem('theme', theme);
  });

  $effect(() => {
    const hit = current;
    const ahead = neighbours(hits, index);
    const shown = preview;
    untrack(() => void shown?.show(hit, ahead));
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

  async function load(): Promise<void> {
    const asked = query;
    try {
      const answer = await fetchResults(asked);
      if (!answer) return;
      index = selectIndex(answer.results, asked === listed ? (current?.id ?? null) : null);
      listed = asked;
      hits = answer.results;
      ignored = answer.ignored;
      similarWords = answer.similar;
      loaded = true;
      failure = '';
    } catch {
      failure = 'The server does not answer.';
      hits = [];
    }
  }

  let typing: ReturnType<typeof setTimeout> | undefined;
  function typed(): void {
    clearTimeout(typing);
    typing = setTimeout(() => void load(), TYPING_PAUSE);
  }

  function clearSearch(): void {
    query = '';
    search.focus();
    typed();
  }

  let polling: ReturnType<typeof setTimeout> | undefined;
  async function poll(method: 'GET' | 'POST' = 'GET'): Promise<void> {
    clearTimeout(polling);
    try {
      const before = scan;
      scan = await json('/api/scan', { method });
      const progressed = scan.done !== before.done || scan.finished !== before.finished;
      if (progressed) await load();
    } catch {
      failure = 'The server does not answer.';
    }
    if (scan.running) polling = setTimeout(() => void poll(), 500);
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
    preview = new Preview(pages, (state) => Object.assign(view, state));
    search.focus();
    void load();
    void poll();
    return () => preview?.destroy();
  });
</script>

<svelte:window onkeydown={keydown} />

{#snippet row(hit: Hit, position: number)}
  <li>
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
        {#if hit.state !== 'ok'}<span class="state">{hit.state}</span>{/if}
      </span>
      {#if hit.match !== null}<span class="match">{hit.match}%</span>{/if}
    </button>
  </li>
{/snippet}

<nav class={['results', { away: full }]} aria-label="Found documents">
  <div class="top">
    <div class="name">
      <svg viewBox="0 0 22 22" aria-hidden="true">
        <rect width="22" height="22" rx="5.5" fill="var(--text)" />
        <path d="M6.5 4.5h6l3 3v10h-9z" fill="var(--desk)" />
        <circle cx="11" cy="12" r="2.4" fill="var(--text)" />
      </svg>
      Paper Hole
    </div>
    <button
      class={['round', 'rescan', { running: scan.running }]}
      type="button"
      title="Rescan"
      aria-label="Rescan"
      disabled={scan.running}
      onclick={() => void poll('POST')}
    >
      {#if scan.running}<span role="status">{scan.done} / {scan.total}</span>{/if}
      <Icon path={icons.rescan} />
    </button>
  </div>
  {#if scan.error}<p class="note" role="alert">{scan.error}</p>{/if}
  {#if ignored.length}
    <p class="note" role="status">Words under 3 letters are ignored: {ignored.join(', ')}</p>
  {/if}
  <div class="list" tabindex="-1" bind:this={list}>
    <ol>
      {#each parts[0] as hit, position (hit.id)}{@render row(hit, position)}{/each}
    </ol>
    {#if parts[1].length}
      <p class="similar">Similar words<b>{similarWords.join(', ')}</b></p>
      <ol>
        {#each parts[1] as hit, position (hit.id)}{@render row(hit, parts[0].length + position)}{/each}
      </ol>
    {/if}
  </div>
  <div class="keys">
    <span><kbd>←→</kbd>document</span><span><kbd>↑↓</kbd>scroll</span><span><kbd>/</kbd>search</span>
  </div>
</nav>

<main class={['viewer', { full }]}>
  <header class="glass">
    <div class={['toolbar', { away: full }]}>
      <div class="search">
        <Icon path={icons.search} />
        <input
          type="text"
          aria-label="Search documents"
          spellcheck="false"
          autocomplete="off"
          maxlength="200"
          bind:this={search}
          bind:value={query}
          oninput={typed}
        />
        <span class="found" role="status">{loaded ? `${hits.length} found` : ''}</span>
        {#if query}
          <button class="round" type="button" aria-label="Clear search" onclick={clearSearch}>
            <Icon path={icons.clear} />
          </button>
        {/if}
      </div>
      <div class="tools">
        <fieldset class="theme" aria-label="Appearance">
          {#each themes as [value, label, path] (value)}
            <label title={label}>
              <input type="radio" name="theme" aria-label={label} {value} bind:group={theme} />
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
            <button class="round" type="button" aria-label="Previous document" onclick={() => move(-1)}>
              <Icon path={icons.previous} />
            </button>
            {index + 1} of {hits.length}
            <button class="round" type="button" aria-label="Next document" onclick={() => move(1)}>
              <Icon path={icons.next} />
            </button>
          </span>
          {#if view.pages}<span>Page {view.page} / {view.pages}</span>{/if}
          <a class="button" href="{fileUrl(current)}&download=1" download>
            <Icon path={icons.download} />Download
          </a>
          {#if full}
            <button class="button" type="button" onclick={() => (full = false)}>Esc back</button>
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
  {:else if loaded && !current}
    <p class="empty">{query.trim() ? 'No document matches.' : 'No PDF found in the folder.'}</p>
  {:else if current && view.failed}
    <p class="empty">This PDF cannot be opened: it is broken or locked.</p>
  {/if}

  {#if full && current}
    <button class="side-button left" type="button" aria-label="Previous document" onclick={() => move(-1)}>
      <Icon path={icons.previous} />
    </button>
    <button class="side-button right" type="button" aria-label="Next document" onclick={() => move(1)}>
      <Icon path={icons.next} />
    </button>
  {/if}
</main>
