<script lang="ts">
  import { onMount, tick, untrack } from 'svelte';
  import BlackHole from './lib/BlackHole.svelte';
  import { nextSeed, shouldReseed } from './lib/black-hole';
  import Icon from './lib/Icon.svelte';
  import { date, language, monthName, t, type ScanError } from './lib/i18n';
  import {
    byDate,
    dateKeys,
    fileUrl,
    importUrl,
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

  const TYPING_PAUSE = 150;
  const icons = {
    search: 'M7 2.4a4.6 4.6 0 1 0 0 9.2 4.6 4.6 0 0 0 0-9.2ZM10.5 10.5l3.6 3.6',
    clear: 'm4 4 8 8M12 4l-8 8',
    rescan: 'M13.5 8a5.5 5.5 0 1 1-1.7-4M13.6 1.8v2.9h-2.9',
    previous: 'M10 3 5 8l5 5',
    next: 'm6 3 5 5-5 5',
    import: 'M8 10.2V2M4.8 5.2 8 2l3.2 3.2M2.8 13.5h10.4',
    download: 'M8 2v8M4.8 7 8 10.2 11.2 7M2.8 13.5h10.4',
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
  let index = $state(0);
  let loaded = $state(false);
  let failure = $state('');
  let full = $state(false);
  let scan = $state({ running: false, done: 0, total: 0, error: null as ScanError | null, finished: 0 });
  let view = $state<ViewState>({ page: 0, pages: 0, failed: false });
  let theme = $state(storedTheme(localStorage.getItem('theme')));
  let holeSeed = $state(nextSeed(0));

  let importing = $state({ running: false, done: 0, total: 0, copies: 0, failed: [] as string[] });

  let search: HTMLInputElement;
  let picker: HTMLInputElement;
  let list: HTMLDivElement;
  let pages: HTMLDivElement;
  let preview: Preview | undefined = $state.raw();

  const current = $derived<Hit | null>(hits[index] ?? null);
  const showSpace = $derived(!current && !failure);
  const parts = $derived(splitSimilar(hits));
  // Without a search there is no percentage: the list is a tree by date.
  const years = $derived(hits[0]?.match === null ? byDate(hits) : []);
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

  async function load(): Promise<void> {
    const asked = query;
    try {
      const answer = await fetchResults(asked);
      if (!answer) return;
      if (shouldReseed(listed, asked)) holeSeed = nextSeed(holeSeed);
      const ordered = answer.results[0]?.match === null ? treeOrder(answer.results) : answer.results;
      index = selectIndex(ordered, asked === listed ? (current?.id ?? null) : null);
      listed = asked;
      hits = ordered;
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
      failure = t.noAnswer;
    }
    if (scan.running) polling = setTimeout(() => void poll(), 500);
  }

  async function importFiles(files: File[]): Promise<void> {
    if (!files.length) return;
    importing = { running: true, done: 0, total: files.length, copies: 0, failed: [] };
    for (const file of files) {
      const response = await fetch(importUrl(file.lastModified), {
        method: 'POST',
        headers: { 'Content-Type': 'application/pdf', 'X-File-Name': encodeURIComponent(file.name) },
        body: file,
      }).catch(() => null);
      if (!response?.ok) importing.failed.push(file.name);
      // 201 is a new file, 200 one that was already there.
      else if (response.status === 200) importing.copies += 1;
      importing.done += 1;
    }
    importing.running = false;
    await poll('POST');
  }

  function picked(): void {
    const files = [...(picker.files ?? [])];
    // Lets the same file be picked again.
    picker.value = '';
    void importFiles(files);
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
    document.documentElement.lang = language;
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
        {#if hit.state !== 'ok'}<span class="state">{t.states[hit.state]}</span>{/if}
      </span>
      {#if hit.match !== null}<span class="match">{hit.match}%</span>{/if}
    </button>
  </li>
{/snippet}

{#if showSpace}
  <BlackHole seed={holeSeed} />
{/if}

<div class={['left', { away: full }]}>
  <nav class="results" aria-label={t.results}>
    <div class="top">
      <div class="name">
        <img src="/icon.svg" alt="" />
        PaperHole
      </div>
      <button
        class={['round', 'rescan', { running: scan.running }]}
        type="button"
        title={t.rescan}
        aria-label={t.rescan}
        disabled={scan.running}
        onclick={() => void poll('POST')}
      >
        {#if scan.running}<span role="status">{scan.done} / {scan.total}</span>{/if}
        <Icon path={icons.rescan} />
      </button>
    </div>
    {#if scan.error}<p class="note" role="alert">{t.scanErrors[scan.error]}</p>{/if}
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
  {#if !query}
    <div class="import">
      {#if importing.total && !importing.running}
        <p role="status">
          {t.imported(importing.total - importing.copies - importing.failed.length)}{importing.copies
            ? `, ${t.alreadyThere(importing.copies)}`
            : ''}
          {#if importing.failed.length}<b>{t.notImported} {importing.failed.join(', ')}</b>{/if}
        </p>
      {/if}
      <button class="button" type="button" disabled={importing.running} onclick={() => picker.click()}>
        <Icon path={icons.import} />
        {importing.running ? t.importing(importing.done, importing.total) : t.import}
      </button>
    </div>
  {/if}
  <input type="file" accept="application/pdf,.pdf" multiple hidden bind:this={picker} onchange={picked} />
</div>

<main class={['viewer', { full }]}>
  <header class="glass">
    <div class={['toolbar', { away: full }]}>
      <div class="search">
        <Icon path={icons.search} />
        <input
          type="text"
          aria-label={t.search}
          spellcheck="false"
          autocomplete="off"
          maxlength="200"
          bind:this={search}
          bind:value={query}
          oninput={typed}
        />
        <span class="found" role="status">{loaded ? t.found(hits.length) : ''}</span>
        {#if query}
          <button class="round" type="button" aria-label={t.clear} onclick={clearSearch}>
            <Icon path={icons.clear} />
          </button>
        {/if}
      </div>
      <div class="tools">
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
          <a class="button" href="{fileUrl(current)}&download=1" download>
            <Icon path={icons.download} />{t.download}
          </a>
          {#if full}
            <button class="button" type="button" onclick={() => (full = false)}>{t.back}</button>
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
