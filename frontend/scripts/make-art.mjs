/**
 * Draws public/icon.svg and public/space.svg: documents on a spiral around a
 * black hole. Run by hand: node scripts/make-art.mjs. The PNG icons in public/
 * are screenshots of the icons in a browser.
 *
 * The documents come in from outside the picture at 10 o'clock and go around one
 * and a half times. The icon shows 16, the wide space.svg has more on the way in.
 *
 * Lengths are in radii of the hole. Outside of ISCO, the last stable orbit at 3,
 * the documents drift inwards slowly. Inside they fall on the exact path of a
 * free fall from there, r = 6M / (1 + 12 / phi^2), Mummery & Balbus 2022,
 * arXiv:2209.03579. What orbits is not stretched towards the hole but along its
 * path, into a thin stream. The amount is the tide, 1 + (TIDE / r)^3, at each
 * point of a document, which gets narrower by the same factor. Seen from outside
 * nothing crosses the edge: the last document ends in a line that fades there.
 */
import { writeFileSync } from 'node:fs';

/** Seen from 30 degrees above the disk. */
const TILT = Math.sin(Math.PI / 6);
const ISCO = 3;
const TIDE = 2.5;
const END = 1.1;
/** Distance of the eye: far documents get smaller. */
const EYE = 16;

const n = (value) => String(Math.round(value * 10) / 10);
const smooth = (from, to, value) => {
  const x = Math.min(1, Math.max(0, (value - from) / (to - from)));
  return x * x * (3 - 2 * x);
};

function random(seed) {
  return () => {
    seed = (seed + 0x6d2b79f5) | 0;
    let x = Math.imul(seed ^ (seed >>> 15), 1 | seed);
    x = (x + Math.imul(x ^ (x >>> 7), 61 | x)) ^ x;
    return ((x ^ (x >>> 14)) >>> 0) / 4294967296;
  };
}

/** Way inwards per radian: the slow drift, and the free fall inside of ISCO. */
const drift = (r, pitch) =>
  pitch * r + (r < ISCO ? 2 * Math.SQRT2 * r * r * (1 / (2 * r) - 1 / (2 * ISCO)) ** 1.5 : 0);
const stretch = (r) => 1 + (TIDE / r) ** 3;

function scene({ cx, cy, size, turn, angle, join, open, pitch, gap, width, height, count, seed }) {
  const rand = random(seed);

  const [cos, sin] = [Math.cos(turn), Math.sin(turn)];
  /**
   * A point of the plane on the picture, with a little perspective. Close to the
   * hole its light is bent outwards, so that r = 1 is the edge all around.
   */
  const project = ([x, y]) => {
    const near = 1 / (1 - (y * Math.sqrt(1 - TILT ** 2)) / EYE);
    const [px, py] = [x * near, y * near * TILT];
    const r = Math.hypot(x, y);
    const bent = size * (1 + (r / Math.hypot(px, py) - 1) / Math.max(r, 1) ** 1.6);
    return [
      cx + bent * (px * cos - py * sin),
      cy + bent * (px * sin + py * cos),
    ];
  };
  const path = (points, close = true) =>
    'M' + points.map((p) => project(p).map(n).join(' ')).join('L') + (close ? 'Z' : '');

  // One walk along the path, from the edge of the hole outwards.
  const middle = [];
  let [r, phi] = [END, angle];
  function walk(material) {
    const steps = 200;
    const points = [];
    for (let i = 0; i <= steps; i++) {
      // Before they are caught, the documents come in on an open orbit, a hyperbola.
      const before = Math.max(0, angle - phi - join);
      const drop = drift(r, pitch) + (r * open * Math.sin(before)) / (1 + open * Math.cos(before));
      const slope = Math.hypot(drop, r);
      points.push({ r, phi, out: r / slope, ahead: drop / slope });
      middle.push([r * Math.cos(phi), r * Math.sin(phi)]);
      if (i === steps) break;
      const step = (stretch(r) * material) / steps / slope;
      r += drop * step;
      phi -= step;
    }
    return points;
  }

  /** The surface of the next document. Its upper edge is behind, away from the hole. */
  function sheet(last) {
    const points = walk(height).reverse();
    /** x and y from 0 to 1, y = 0 is the upper edge. */
    const at = (x, y) => {
      const t = Math.min(1, Math.max(0, y)) * (points.length - 1);
      const i = Math.min(points.length - 2, Math.floor(t));
      const mix = (key) => points[i][key] + (points[i + 1][key] - points[i][key]) * (t - i);
      const thin = last ? 0.2 + 0.8 * (1 - smooth(0.1, 0.75, y)) : 1;
      const across = (((x - 0.5) * width) / stretch(mix('r'))) * thin;
      const [dr, dt] = [mix('out') * across, mix('ahead') * across];
      const [cos, sin] = [Math.cos(mix('phi')), Math.sin(mix('phi'))];
      return [(mix('r') + dr) * cos - dt * sin, (mix('r') + dr) * sin + dt * cos];
    };
    return { at };
  }

  function draw({ at }, last) {
    const along = (x, from, to, steps = last ? 90 : 24) =>
      Array.from({ length: steps + 1 }, (_, i) => at(x, from + ((to - from) * i) / steps));
    const outline = [
      at(0.07, 0), at(0.7, 0), at(1, 0.22),
      ...along(1, 0.22, 0.95), at(0.98, 0.985), at(0.93, 1),
      at(0.07, 1), at(0.02, 0.985), ...along(0, 0.95, 0.05), at(0.02, 0.015),
    ];
    const bar = (x0, x1, y, h) => path([at(x0, y), at(x1, y), at(x1, y + h), at(x0, y + h)]);
    const widths = [0.88, 0.8, 0.88, 0.74, 0.88, 0.84, 0.56];
    const text = widths.map((x, i) => bar(0.14, x, 0.34 + i * 0.083, 0.032)).join('');
    return (
      `<g${last ? ' mask="url(#fall)"' : ''}><path fill="url(#paper)" d="${path(outline)}"/>` +
      `<path fill="#7d828e" d="${text}"/><path fill="#3f74b5" d="${bar(0.14, 0.56, 0.16, 0.055)}"/>` +
      `<path fill="#aeb3bd" d="${path([at(0.7, 0), at(0.72, 0.2), at(1, 0.22)])}"/></g>`
    );
  }

  const sheets = [];
  for (let i = 0; i < count; i++) {
    sheets.unshift(sheet(i === 0));
    walk(gap);
  }

  // Glowing gas: arcs in the plane, brighter and hotter close to the hole.
  const arcs = (count, from, to, width, opacity, paint) =>
    Array.from({ length: count }, () => {
      const r0 = from + (to - from) * rand() ** 1.6;
      const [a0, length] = [rand() * 7, 0.7 + rand() * 2.2];
      const points = Array.from({ length: 16 }, (_, i) => {
        const a = a0 + (length * i) / 15;
        const rr = r0 * (1 - (0.06 * i) / 15);
        return [rr * Math.cos(a), rr * Math.sin(a)];
      });
      const shade = opacity * (0.4 + 0.6 * rand()) * (1 - (0.6 * (r0 - from)) / (to - from));
      return `<path stroke="url(#${paint})" stroke-width="${n(size * width * (0.3 + rand()))}" opacity="${shade.toFixed(2)}" d="${path(points, false)}"/>`;
    }).join('');

  const at = (dx, dy) => `${n(cx + dx * size)} ${n(cy + dy * size)}`.split(' ');
  const line = (id, [x1, y1], [x2, y2], stops) =>
    `<linearGradient id="${id}" gradientUnits="userSpaceOnUse" x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}">${colors(stops)}</linearGradient>`;
  const round = (id, radius, stops) =>
    `<radialGradient id="${id}" gradientUnits="userSpaceOnUse" cx="${n(cx)}" cy="${n(cy)}" r="${n(size * radius)}">${colors(stops)}</radialGradient>`;
  const colors = (stops) =>
    stops.map(([at, color, opacity = 1]) => `<stop offset="${at}" stop-color="${color}"${opacity < 1 ? ` stop-opacity="${opacity}"` : ''}/>`).join('');
  const blur = (id, by) =>
    `<filter id="${id}" x="-30%" y="-30%" width="160%" height="160%"><feGaussianBlur stdDeviation="${n(size * by)}"/></filter>`;
  const circle = (radius, rest) => `<circle cx="${n(cx)}" cy="${n(cy)}" r="${n(size * radius)}" ${rest}/>`;

  const defs =
    line('hot', at(-2, -0.9), at(2, 1.1), [[0, '#4fb8ff'], [0.28, '#a5ecff'], [0.48, '#b79bff'], [0.66, '#ffd08a'], [1, '#ff9a3d']]) +
    line('cool', at(-4, -1), at(4, 1.4), [[0, '#3d58d8'], [0.45, '#6a4fd0'], [0.75, '#a0608f'], [1, '#5a3fc0']]) +
    round('glow', 4.4, [[0.2, '#7a5cff', 0.5], [0.45, '#3a2f9a', 0.28], [1, '#1a1650', 0]]) +
    // Light from close to the edge arrives dimmer and redder.
    round('paper', 4, [[0.27, '#ffb27a'], [0.33, '#ffe2c2'], [0.5, '#f4f4f6'], [1, '#fafbfd']]) +
    round('sink', 1.5, [[0.735, '#000'], [0.8, '#fff']]) +
    `<mask id="fall" maskUnits="userSpaceOnUse" x="0" y="0" width="100%" height="100%">${circle(1.5, 'fill="url(#sink)"')}<path fill="#fff" fill-rule="evenodd" d="M-999-999H9999V9999H-999ZM${n(cx - 1.49 * size)} ${n(cy)}a${n(1.49 * size)} ${n(1.49 * size)} 0 1 0 ${n(2.98 * size)} 0a${n(1.49 * size)} ${n(1.49 * size)} 0 1 0 ${n(-2.98 * size)} 0Z"/></mask>` +
    blur('soft', 0.16) + blur('fine', 0.012) + blur('halo', 0.09) +
    `<filter id="shade"><feDropShadow dx="0" dy="${n(size * 0.03)}" stdDeviation="${n(size * 0.05)}" flood-color="#05030f" flood-opacity=".75"/></filter>`;

  const art =
    `<path fill="url(#glow)" d="M-999-999H9999V9999H-999Z"/>` +
    `<g fill="none" stroke-linecap="round">` +
    `<g filter="url(#soft)">${arcs(26, 2.2, 4.2, 0.34, 0.3, 'cool')}${arcs(22, 1.45, 2.3, 0.32, 0.55, 'hot')}</g>` +
    `<g filter="url(#fine)">${arcs(80, 2, 4.4, 0.03, 0.6, 'cool')}${arcs(120, 1.4, 2.6, 0.03, 1, 'hot')}</g>` +
    `<path filter="url(#halo)" stroke="#c9d6ff" stroke-opacity=".11" stroke-width="${n(size * 0.5)}" d="${path(middle.filter((_, i) => i % 40 === 0 && i > 250), false)}"/></g>` +
    circle(1.05, `fill="none" stroke="url(#hot)" stroke-width="${n(size * 0.2)}" filter="url(#halo)"`) +
    circle(1, 'fill="#000"') +
    circle(1.01, `fill="none" stroke="url(#hot)" stroke-width="${n(size * 0.035)}"`) +
    `<g filter="url(#shade)">${sheets.map((s, i) => draw(s, i === sheets.length - 1)).join('')}</g>`;

  return { defs, art, rand };
}

function stars(count, width, height, rand) {
  return Array.from({ length: count }, () => {
    const big = rand() ** 6;
    return `<circle cx="${n(rand() * width)}" cy="${n(rand() * height)}" r="${n(0.7 + big * 2)}" opacity="${(0.2 + rand() * 0.6).toFixed(2)}"/>`;
  }).join('');
}

const svg = (width, height, defs, body) =>
  `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${width} ${height}"><defs>${defs}</defs>${body}</svg>\n`;
const save = (name, content) =>
  writeFileSync(new URL(`../public/${name}`, import.meta.url), content);

const icon = scene({ cx: 478, cy: 560, size: 106, turn: 0.1, angle: 0.8, join: 7.72, open: 1.3, pitch: 0.1, gap: 0.27, width: 0.98, height: 1.29, count: 16, seed: 7 });
const sky = `<path fill="#080a18" d="M0 0H1024V1024H0Z"/><g fill="#fff">${stars(70, 1024, 1024, icon.rand)}</g>`;
const rim = '<linearGradient id="rim" x2="0" y2="1"><stop stop-color="#8d9098"/><stop offset=".4" stop-color="#3a3c44"/><stop offset="1" stop-color="#55575f"/></linearGradient>';
const box = 'x="38" y="38" width="948" height="948" rx="214"';
save('icon.svg', svg(1024, 1024, `${icon.defs}${rim}<clipPath id="box"><rect ${box}/></clipPath>`,
  `<g clip-path="url(#box)">${sky}${icon.art}</g><rect ${box} fill="none" stroke="url(#rim)" stroke-width="12"/>`));
// Without corners, for systems that cut their own: the source of icon-full-512.png.
save('../scripts/icon-full.svg', svg(1024, 1024, icon.defs, sky + icon.art));

const space = scene({ cx: 1200, cy: 720, size: 118, turn: 0.22, angle: 0.8, join: 7.72, open: 1.3, pitch: 0.1, gap: 0.24, width: 0.8, height: 1.02, count: 30, seed: 11 });
save('space.svg', svg(2400, 1500, space.defs,
  `<path fill="#080a18" d="M0 0H2400V1500H0Z"/><g fill="#fff">${stars(260, 2400, 1500, space.rand)}</g>${space.art}`));
