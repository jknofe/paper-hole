/**
 * Generates docs/banner.svg from the seeded black hole art in
 * src/lib/black-hole.ts. Run by hand: node frontend/scripts/make-banner.mjs.
 */
import { mkdirSync, writeFileSync } from 'node:fs';
import { dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  BH_CX,
  BH_CY,
  DEFAULT_BLUR,
  generateBlackHole,
} from '../src/lib/black-hole.ts';

const WIDTH = 1280;
const HEIGHT = 320;
const RADIUS = 18;
const SCALE = 0.56;
const TARGET_X = 890;
const TARGET_Y = 166;

const scene = generateBlackHole(0, DEFAULT_BLUR);
const { palette } = scene;

const defsEnd = '</defs>';
const defsClose = scene.body.indexOf(defsEnd);
if (!scene.body.startsWith('<defs>') || defsClose === -1) {
  throw new Error('Expected black hole scene body to start with a <defs> block');
}
const sceneDefs = scene.body.slice('<defs>'.length, defsClose);
const sceneLayers = scene.body.slice(defsClose + defsEnd.length);

const tx = (TARGET_X - BH_CX * SCALE).toFixed(2);
const ty = (TARGET_Y - BH_CY * SCALE).toFixed(2);

const bannerDefs = [
  `<clipPath id="banner-clip"><rect width="${WIDTH}" height="${HEIGHT}" rx="${RADIUS}"/></clipPath>`,
  '<linearGradient id="banner-scrim" x1="0" y1="0" x2="1" y2="0">',
  '<stop offset="0%" stop-color="#04030b" stop-opacity="0.86"/>',
  '<stop offset="32%" stop-color="#04030b" stop-opacity="0.68"/>',
  '<stop offset="52%" stop-color="#04030b" stop-opacity="0.24"/>',
  '<stop offset="68%" stop-color="#04030b" stop-opacity="0"/>',
  '</linearGradient>',
  '<linearGradient id="banner-title-fill" x1="0" y1="0" x2="0" y2="1">',
  '<stop offset="0%" stop-color="#ffffff"/>',
  '<stop offset="100%" stop-color="#d6e2ff"/>',
  '</linearGradient>',
  '<linearGradient id="banner-accent" x1="0" y1="0" x2="1" y2="0">',
  `<stop offset="0%" stop-color="${palette.innerGold}"/>`,
  `<stop offset="55%" stop-color="${palette.outerViolet}"/>`,
  `<stop offset="100%" stop-color="${palette.jetCobalt}"/>`,
  '</linearGradient>',
  '<linearGradient id="banner-border" x1="0" y1="0" x2="1" y2="1">',
  '<stop offset="0%" stop-color="#ffffff" stop-opacity="0.24"/>',
  '<stop offset="50%" stop-color="#a88cff" stop-opacity="0.16"/>',
  '<stop offset="100%" stop-color="#ffffff" stop-opacity="0.14"/>',
  '</linearGradient>',
  '<filter id="banner-text-shadow" x="-10%" y="-20%" width="120%" height="150%">',
  '<feDropShadow dx="0" dy="3" stdDeviation="6" flood-color="#020108" flood-opacity="0.72"/>',
  '</filter>',
].join('');

const fontFamily =
  "-apple-system, BlinkMacSystemFont, 'Segoe UI', 'Helvetica Neue', Arial, sans-serif";

const svg =
  `<svg xmlns="http://www.w3.org/2000/svg" width="${WIDTH}" height="${HEIGHT}" viewBox="0 0 ${WIDTH} ${HEIGHT}" role="img" aria-label="PaperHole — Search, preview, tag, and bundle your local PDFs.">` +
  `<defs>${sceneDefs}${bannerDefs}</defs>` +
  '<g clip-path="url(#banner-clip)">' +
  `<rect width="${WIDTH}" height="${HEIGHT}" fill="#020206"/>` +
  `<g transform="translate(${tx} ${ty}) scale(${SCALE})">${sceneLayers}</g>` +
  `<rect width="${WIDTH}" height="${HEIGHT}" fill="url(#banner-scrim)"/>` +
  '<g filter="url(#banner-text-shadow)">' +
  `<text x="58" y="158" font-family="${fontFamily}" font-size="76" font-weight="800" letter-spacing="-2.2" fill="url(#banner-title-fill)">PaperHole</text>` +
  `<rect x="60" y="188" width="68" height="3" rx="1.5" fill="url(#banner-accent)"/>` +
  `<text x="60" y="222" font-family="${fontFamily}" font-size="19" font-weight="400" fill="#d4dcf2" opacity="0.92">Search, preview, tag, and bundle your local PDFs.</text>` +
  '</g>' +
  '</g>' +
  `<rect x="0.75" y="0.75" width="${WIDTH - 1.5}" height="${HEIGHT - 1.5}" rx="${RADIUS - 0.75}" fill="none" stroke="url(#banner-border)" stroke-width="1.5"/>` +
  '</svg>\n';

const outPath = fileURLToPath(new URL('../../docs/banner.svg', import.meta.url));
mkdirSync(dirname(outPath), { recursive: true });
writeFileSync(outPath, svg, 'utf8');
console.log(`Wrote ${outPath} (${Buffer.byteLength(svg, 'utf8')} bytes)`);
