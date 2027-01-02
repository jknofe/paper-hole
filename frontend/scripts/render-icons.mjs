/**
 * Rasterizes public/icon.svg and scripts/icon-full.svg into exact-dimension PNGs
 * using headless Google Chrome + <canvas>.
 *
 * Run by hand:
 *   node frontend/scripts/render-icons.mjs [--preview /tmp/paperhole-icon-check.png]
 */
import { execFileSync } from 'node:child_process';
import { readFileSync, unlinkSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const CHROME = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';

const iconSvg = readFileSync(new URL('../public/icon.svg', import.meta.url), 'utf8');
const fullSvg = readFileSync(new URL('./icon-full.svg', import.meta.url), 'utf8');

const previewIdx = process.argv.indexOf('--preview');
const previewPath = previewIdx !== -1 ? process.argv[previewIdx + 1] : null;

const jobs = [
  { id: 'icon-192', svg: iconSvg, size: 192, bg: null, out: fileURLToPath(new URL('../public/icon-192.png', import.meta.url)) },
  { id: 'icon-512', svg: iconSvg, size: 512, bg: null, out: fileURLToPath(new URL('../public/icon-512.png', import.meta.url)) },
  { id: 'icon-full-512', svg: fullSvg, size: 512, bg: '#070514', out: fileURLToPath(new URL('../public/icon-full-512.png', import.meta.url)) },
];

const html = `<!doctype html>
<html>
<body>
<pre id="out"></pre>
<script>
const jobs = ${JSON.stringify(jobs.map(({ id, svg, size, bg }) => ({ id, svg, size, bg })))};
const makePreview = ${JSON.stringify(Boolean(previewPath))};

function loadImg(svg) {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.onload = () => resolve(img);
    img.onerror = (e) => reject(new Error('SVG load failed: ' + e));
    img.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svg);
  });
}

function roundRectPath(ctx, x, y, w, h, r) {
  ctx.beginPath();
  ctx.moveTo(x + r, y);
  ctx.arcTo(x + w, y, x + w, y + h, r);
  ctx.arcTo(x + w, y + h, x, y + h, r);
  ctx.arcTo(x, y + h, x, y, r);
  ctx.arcTo(x, y, x + w, y, r);
  ctx.closePath();
}

(async () => {
  const results = {};
  const loaded = {};
  for (const job of jobs) {
    const img = await loadImg(job.svg);
    loaded[job.id] = img;
    const c = document.createElement('canvas');
    c.width = job.size;
    c.height = job.size;
    const ctx = c.getContext('2d');
    if (job.bg) {
      ctx.fillStyle = job.bg;
      ctx.fillRect(0, 0, job.size, job.size);
    }
    ctx.drawImage(img, 0, 0, job.size, job.size);
    results[job.id] = c.toDataURL('image/png');
  }
  if (makePreview) {
    const p = document.createElement('canvas');
    p.width = 560;
    p.height = 310;
    const ctx = p.getContext('2d');
    ctx.fillStyle = '#5a1e1c';
    ctx.fillRect(0, 0, p.width, p.height);
    // 256px favicon/badge preview
    ctx.drawImage(loaded['icon-512'], 24, 24, 256, 256);
    // 128px macOS squircle maskable preview
    ctx.save();
    roundRectPath(ctx, 310, 28, 128, 128, 29);
    ctx.clip();
    ctx.drawImage(loaded['icon-full-512'], 310, 28, 128, 128);
    ctx.restore();
    // 64px Dock squircle preview
    ctx.save();
    roundRectPath(ctx, 310, 186, 64, 64, 14.5);
    ctx.clip();
    ctx.drawImage(loaded['icon-full-512'], 310, 186, 64, 64);
    ctx.restore();
    // 64px Android circle mask preview
    ctx.save();
    ctx.beginPath();
    ctx.arc(432, 218, 32, 0, Math.PI * 2);
    ctx.clip();
    ctx.drawImage(loaded['icon-full-512'], 400, 186, 64, 64);
    ctx.restore();
    // 28px sidebar icon preview
    ctx.drawImage(loaded['icon-512'], 492, 204, 28, 28);
    results['__preview__'] = p.toDataURL('image/png');
  }
  document.getElementById('out').textContent = JSON.stringify(results);
})().catch((err) => {
  document.getElementById('out').textContent = JSON.stringify({ __error__: String(err) });
});
</script>
</body>
</html>`;

const tmpHtml = join(tmpdir(), `paperhole-render-${Date.now()}-${process.pid}.html`);
writeFileSync(tmpHtml, html, 'utf8');

try {
  const dom = execFileSync(
    CHROME,
    [
      '--headless=new',
      '--disable-gpu',
      '--virtual-time-budget=5000',
      '--dump-dom',
      pathToFileURL(tmpHtml).href,
    ],
    { encoding: 'utf8', maxBuffer: 25 * 1024 * 1024 },
  );
  const match = dom.match(/<pre id="out">([\s\S]*?)<\/pre>/);
  if (!match || !match[1].trim()) throw new Error('Chrome dump-dom did not return JSON payload');
  const data = JSON.parse(match[1]);
  if (data.__error__) throw new Error(data.__error__);

  for (const job of jobs) {
    const uri = data[job.id];
    const b64 = uri.replace(/^data:image\/png;base64,/, '');
    const buf = Buffer.from(b64, 'base64');
    writeFileSync(job.out, buf);
    console.log(`Wrote ${job.out} (${buf.length} bytes)`);
  }
  if (previewPath && data.__preview__) {
    const b64 = data.__preview__.replace(/^data:image\/png;base64,/, '');
    writeFileSync(previewPath, Buffer.from(b64, 'base64'));
    console.log(`Wrote preview ${previewPath}`);
  }
} finally {
  try {
    unlinkSync(tmpHtml);
  } catch {
    // Ignore cleanup errors.
  }
}
