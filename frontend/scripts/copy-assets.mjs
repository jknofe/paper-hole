// PDF.js loads these at run time; serving them ourselves keeps the app offline.
import { cpSync, rmSync } from 'node:fs';

const from = new URL('../node_modules/pdfjs-dist/', import.meta.url);
const to = new URL('../public/pdfjs/', import.meta.url);
rmSync(to, { recursive: true, force: true });
for (const folder of ['cmaps', 'standard_fonts', 'wasm', 'iccs']) {
  cpSync(new URL(folder, from), new URL(folder, to), { recursive: true });
}
cpSync(new URL('legacy/web/images', from), new URL('images', to), { recursive: true });
