/** The PDF.js viewer: one view, the open document and its neighbours. */
import {
  AnnotationEditorType,
  getDocument,
  GlobalWorkerOptions,
  PixelsPerInch,
  type PDFDocumentLoadingTask,
  PDFWorker,
} from 'pdfjs-dist/legacy/build/pdf.mjs';
import workerUrl from 'pdfjs-dist/legacy/build/pdf.worker.min.mjs?url';
import { EventBus, PDFFindController, PDFLinkService, PDFViewer } from 'pdfjs-dist/legacy/web/pdf_viewer.mjs';
import { fileUrl, type Hit } from './logic';

GlobalWorkerOptions.workerSrc = workerUrl;

const assets = {
  cMapUrl: '/pdfjs/cmaps/',
  standardFontDataUrl: '/pdfjs/standard_fonts/',
  wasmUrl: '/pdfjs/wasm/',
  iccUrl: '/pdfjs/iccs/',
};

export interface ViewState {
  page: number;
  pages: number;
  failed: boolean;
}

export class Preview {
  #container: HTMLDivElement;
  #report: (state: Partial<ViewState>) => void;
  #bus = new EventBus();
  #links: PDFLinkService;
  #find: PDFFindController;
  #viewer: PDFViewer;
  #tasks = new Map<string, PDFDocumentLoadingTask>();
  // One worker for all documents: closing one then leaves the others running.
  #worker = new PDFWorker();
  #hit: Hit | null = null;
  #shown = '';
  #pageWidth = 0;
  #full = false;
  #ready = false;
  #resizing: ResizeObserver;

  constructor(container: HTMLDivElement, report: (state: Partial<ViewState>) => void) {
    this.#container = container;
    this.#report = report;
    // Links out of a document must not make the browser call another host.
    this.#links = new PDFLinkService({ eventBus: this.#bus });
    this.#links.externalLinkEnabled = false;
    this.#find = new PDFFindController({ eventBus: this.#bus, linkService: this.#links });
    this.#viewer = new PDFViewer({
      container,
      eventBus: this.#bus,
      linkService: this.#links,
      findController: this.#find,
      annotationEditorMode: AnnotationEditorType.DISABLE,
      imageResourcesPath: '/pdfjs/images/',
    });
    this.#links.setViewer(this.#viewer);
    this.#bus.on('pagesinit', () => {
      this.#ready = true;
      this.#fit();
      this.#goToMatch();
    });
    this.#bus.on('pagechanging', (event: { pageNumber: number }) =>
      this.#report({ page: event.pageNumber }),
    );
    // Marks the document whose target page is on screen, for timing and checks.
    this.#bus.on('pagerendered', (event: { pageNumber: number }) => {
      if (this.#hit && event.pageNumber === this.#hit.page) {
        container.dataset.rendered = String(this.#hit.id);
      }
    });
    this.#resizing = new ResizeObserver(() => this.#ready && this.#fit());
    this.#resizing.observe(container);
  }

  #key(hit: Hit): string {
    return `${hit.id}:${hit.version}`;
  }

  #load(hit: Hit): PDFDocumentLoadingTask {
    let task = this.#tasks.get(this.#key(hit));
    if (!task) {
      task = getDocument({
        url: fileUrl(hit),
        worker: this.#worker,
        // Pages are set up when they come into view. PDF.js sets them all up
        // otherwise, and fails if the document is closed meanwhile.
        disableAutoFetch: true,
        ...assets,
      });
      // A prefetched file that cannot be opened is reported when it is shown.
      task.promise.catch(() => {});
      this.#tasks.set(this.#key(hit), task);
    }
    return task;
  }

  #clear(): void {
    this.#ready = false;
    this.#shown = '';
    delete this.#container.dataset.rendered;
    // PDF.js takes null to close the document; its types do not say so.
    this.#viewer.setDocument(null as never);
    this.#links.setDocument(null);
  }

  /** Open a document at its best page, or move there if it is already open. */
  async show(hit: Hit | null, ahead: Hit[]): Promise<void> {
    const before = this.#hit;
    this.#hit = hit;
    if (!hit) {
      this.#clear();
      this.#report({ page: 0, pages: 0, failed: false });
      return;
    }
    const key = this.#key(hit);
    if (key === this.#shown) {
      const same = before?.page === hit.page && before.highlight.join(' ') === hit.highlight.join(' ');
      if (!same && this.#ready) this.#goToMatch();
    } else {
      this.#clear();
      this.#shown = key;
      this.#report({ page: hit.page, pages: 0, failed: false });
      try {
        const document = await this.#load(hit).promise;
        const first = await document.getPage(1);
        if (this.#shown !== key) return;
        this.#pageWidth = first.getViewport({ scale: PixelsPerInch.PDF_TO_CSS_UNITS }).width;
        this.#report({ pages: document.numPages });
        this.#viewer.setDocument(document);
        this.#links.setDocument(document);
      } catch {
        if (this.#shown === key) this.#report({ failed: true });
      }
    }
    this.#prefetch([hit, ...ahead]);
  }

  #prefetch(wanted: Hit[]): void {
    const keys = new Set(wanted.map((hit) => this.#key(hit)));
    for (const [key, task] of this.#tasks) {
      if (!keys.has(key) && key !== this.#shown) {
        this.#tasks.delete(key);
        // Closing a half-loaded document makes the worker throw.
        void task.promise.catch(() => {}).then(() => task.destroy());
      }
    }
    wanted.forEach((hit) => this.#load(hit));
  }

  /** Height of the glass header, which the pages scroll underneath. */
  #header(): number {
    return parseFloat(getComputedStyle(this.#container).paddingTop) || 0;
  }

  #goToMatch(): void {
    const hit = this.#hit;
    if (!hit) return;
    const page = Math.min(hit.page, this.#viewer.pagesCount);
    this.#viewer.currentPageNumber = page;
    const view = this.#viewer.getPageView(page - 1);
    this.#container.scrollTop = page === 1 ? 0 : view.div.offsetTop - this.#header();
    // PDF.js searches from the current page on and scrolls to the first match.
    this.#bus.dispatch('find', {
      source: this,
      type: 'again',
      query: hit.highlight,
      highlightAll: true,
      caseSensitive: false,
      entireWord: false,
      findPrevious: false,
      matchDiacritics: false,
    });
  }

  #fit(): void {
    const room = this.#container.clientWidth - (this.#full ? 150 : 48);
    const width = Math.min(room, this.#full ? 1200 : 840);
    if (this.#pageWidth && width > 0) {
      this.#viewer.currentScaleValue = String(width / this.#pageWidth);
    }
  }

  setFull(full: boolean): void {
    this.#full = full;
    if (this.#ready) this.#fit();
  }

  scroll(by: number): void {
    this.#container.scrollBy({ top: by });
  }

  destroy(): void {
    this.#resizing.disconnect();
    this.#clear();
    for (const task of this.#tasks.values()) void task.destroy();
    this.#tasks.clear();
    this.#worker.destroy();
  }
}
