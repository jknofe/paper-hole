/**
 * Generates PaperHole's simplified, bold app icons:
 *   - public/icon.svg (squircle badge for favicon & 28px sidebar header)
 *   - scripts/icon-full.svg (full-bleed square source for maskable / apple-touch-icon)
 *
 * Run by hand:
 *   node frontend/scripts/make-art.mjs
 * Then rasterize PNGs:
 *   node frontend/scripts/render-icons.mjs
 */
import { writeFileSync } from 'node:fs';

const CANVAS = 1024;
/** Seen from 30 degrees above the disk for a bold, readable event horizon. */
const TILT = Math.sin(Math.PI / 6);
const ISCO = 3;
const TIDE = 2.5;
const END = 1.1;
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

/** Way inwards per radian: slow logarithmic drift outside ISCO, free fall inside. */
const drift = (r, pitch) =>
  pitch * r + (r < ISCO ? 2 * Math.SQRT2 * r * r * (1 / (2 * r) - 1 / (2 * ISCO)) ** 1.5 : 0);
const stretch = (r) => 1 + (TIDE / r) ** 3;

const rect = (x0, x1, y, h) => [
  [x0, y],
  [x1, y],
  [x1, y + h],
  [x0, y + h],
];

// Clean, icon-grade document glyphs readable down to 28px–64px.
// Face 0 is the inner stretched sheet entering the horizon; Face 1 is the hero page.
const ICON_FACES = [
  [
    ['#6e5bd6', [rect(0.16, 0.62, 0.16, 0.085)]],
    ['#7d869c', [rect(0.16, 0.84, 0.36, 0.06), rect(0.16, 0.72, 0.52, 0.06)]],
  ],
  [
    ['#4f6fe0', [rect(0.16, 0.56, 0.16, 0.09)]],
    [
      '#737d94',
      [
        rect(0.16, 0.84, 0.36, 0.06),
        rect(0.16, 0.84, 0.5, 0.06),
        rect(0.16, 0.64, 0.64, 0.06),
      ],
    ],
    ['#9066dc', [rect(0.16, 0.44, 0.79, 0.06)]],
  ],
];

function scene({ cx, cy, size, turn, angle, pitch, gap, width, height, count, seed }) {
  const rand = random(seed);
  const [cos, sin] = [Math.cos(turn), Math.sin(turn)];

  const edge = (c, s) => {
    const [half, power] = s < 0 ? [0.88, 2] : [0.56, 2.7];
    return (Math.abs(c) ** power + Math.abs(s / half) ** power) ** (-1 / power);
  };

  let minX = Infinity;
  let minY = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;
  const track = (px, py) => {
    if (px < minX) minX = px;
    if (py < minY) minY = py;
    if (px > maxX) maxX = px;
    if (py > maxY) maxY = py;
  };

  const project = ([x, y], trackBounds = false) => {
    const near = 1 / (1 - (y * Math.sqrt(1 - TILT ** 2)) / EYE);
    const [px, py] = [x * near, y * near * TILT];
    const [r, flat] = [Math.hypot(x, y), Math.hypot(px, py)];
    const bent = size * (1 + (edge(px / flat, py / flat) / flat - 1 / r) * r ** 0.4);
    const sx = cx + bent * (px * cos - py * sin);
    const sy = cy + bent * (px * sin + py * cos);
    if (trackBounds) track(sx, sy);
    return [sx, sy];
  };

  const path = (points, close = true, trackBounds = false) =>
    'M' +
    points.map((p) => project(p, trackBounds).map(n).join(' ')).join('L') +
    (close ? 'Z' : '');

  let [r, phi] = [END, angle];
  function walk(material) {
    const steps = 160;
    const points = [];
    for (let i = 0; i <= steps; i++) {
      const drop = drift(r, pitch);
      const slope = Math.hypot(drop, r);
      points.push({ r, phi, out: r / slope, ahead: drop / slope });
      if (i === steps) break;
      const step = (stretch(r) * material) / steps / slope;
      r += drop * step;
      phi -= step;
    }
    return points;
  }

  function sheet(last) {
    const points = walk(height).reverse();
    const at = (x, y) => {
      const t = Math.min(1, Math.max(0, y)) * (points.length - 1);
      const i = Math.min(points.length - 2, Math.floor(t));
      const mix = (key) => points[i][key] + (points[i + 1][key] - points[i][key]) * (t - i);
      const thin = last ? 0.25 + 0.75 * (1 - smooth(0.12, 0.78, y)) : 1;
      const across = (((x - 0.5) * width) / stretch(mix('r'))) * thin;
      const [dr, dt] = [mix('out') * across, mix('ahead') * across];
      const [c, s] = [Math.cos(mix('phi')), Math.sin(mix('phi'))];
      return [(mix('r') + dr) * c - dt * s, (mix('r') + dr) * s + dt * c];
    };
    return { at };
  }

  function drawSheet({ at }, last, face) {
    const along = (x, from, to, steps = last ? 72 : 24) =>
      Array.from({ length: steps + 1 }, (_, i) => at(x, from + ((to - from) * i) / steps));
    const outline = [
      at(0.08, 0),
      at(0.68, 0),
      at(1, 0.22),
      ...along(1, 0.22, 0.94),
      at(0.98, 0.98),
      at(0.92, 1),
      at(0.08, 1),
      at(0.02, 0.98),
      ...along(0, 0.94, 0.06),
      at(0.02, 0.02),
    ];
    const shape = (points) =>
      path(
        points.flatMap(([x, y], i) => {
          const [x1, y1] = points[(i + 1) % points.length];
          const steps = Math.max(1, Math.ceil(Math.abs(y1 - y) * (last ? 64 : 16)));
          return Array.from({ length: steps }, (_, k) =>
            at(x + ((x1 - x) * k) / steps, y + ((y1 - y) * k) / steps),
          );
        }),
      );
    const print = ICON_FACES[face % ICON_FACES.length]
      .map(([color, polygons]) => `<path fill="${color}" d="${polygons.map(shape).join('')}"/>`)
      .join('');
    return (
      `<g${last ? ' mask="url(#fall)"' : ''}>` +
      `<path fill="url(#paper)" d="${path(outline, true, true)}"/>` +
      print +
      `<path fill="#b8c0d4" d="${path([at(0.68, 0), at(0.7, 0.2), at(1, 0.22)])}"/>` +
      `</g>`
    );
  }

  const sheets = [];
  for (let i = 0; i < count; i++) {
    sheets.unshift(sheet(i === 0));
    walk(gap);
  }

  const threads = (nThreads, from, to, w, opacity, paint, fall = 0.16) =>
    Array.from({ length: nThreads }, () => {
      const r0 = from + (to - from) * rand() ** 1.2;
      const [a0, length] = [rand() * Math.PI * 2, 0.9 + rand() * 1.9];
      const points = Array.from({ length: 20 }, (_, i) => {
        const rr = Math.max(1.06, r0 * (1 - (fall * i) / 19));
        return [rr * Math.cos(a0 + (length * i) / 19), rr * Math.sin(a0 + (length * i) / 19)];
      });
      const shade = opacity * (0.45 + 0.55 * rand()) * (1 - (0.45 * (r0 - from)) / (to - from));
      return (
        `<path stroke="url(#${paint})" stroke-width="${n(size * w * (0.55 + 0.65 * rand()))}" ` +
        `opacity="${shade.toFixed(2)}" d="${path(points, false)}"/>`
      );
    }).join('');

  const ring = (radius) =>
    path(
      Array.from({ length: 120 }, (_, i) => [
        radius * Math.cos((i * Math.PI) / 60),
        radius * Math.sin((i * Math.PI) / 60),
      ]),
    );

  const at = (dx, dy) => [
    n(cx + size * (dx * cos - dy * sin)),
    n(cy + size * (dx * sin + dy * cos)),
  ];
  const colors = (stops) =>
    stops
      .map(
        ([offset, color, opacity = 1]) =>
          `<stop offset="${offset}" stop-color="${color}"${opacity < 1 ? ` stop-opacity="${opacity}"` : ''}/>`,
      )
      .join('');
  const line = (id, [x1, y1], [x2, y2], stops) =>
    `<linearGradient id="${id}" gradientUnits="userSpaceOnUse" x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}">${colors(stops)}</linearGradient>`;
  const round = (id, radius, stops) =>
    `<radialGradient id="${id}" gradientUnits="userSpaceOnUse" cx="${n(cx)}" cy="${n(cy)}" r="${n(size * radius)}">${colors(stops)}</radialGradient>`;
  const blur = (id, by) =>
    `<filter id="${id}" x="-40%" y="-40%" width="180%" height="180%"><feGaussianBlur stdDeviation="${n(size * by)}"/></filter>`;

  const defs =
    line('band', at(0, -1), at(0, 0.95), [
      [0, '#cfe4ff'],
      [0.36, '#efeaff'],
      [0.62, '#d8a6ff'],
      [0.77, '#ffe0b0'],
      [0.86, '#ffaa63'],
      [0.94, '#cc5be0'],
      [1, '#7c32e8'],
    ]) +
    line('hot', at(0, -1.5), at(0, 1.3), [
      [0, '#2a6cf0'],
      [0.32, '#8cbfff'],
      [0.52, '#f2efff'],
      [0.72, '#cf86ff'],
      [1, '#982cd8'],
    ]) +
    line('cool', at(0, -2.2), at(0, 2.3), [
      [0, '#2050d0'],
      [0.35, '#4c66e8'],
      [0.58, '#8a4be0'],
      [0.82, '#a430d4'],
      [1, '#4c0f92'],
    ]) +
    round('glow', 3.4, [
      [0, '#5a1ec8', 0.65],
      [0.42, '#2d1278', 0.42],
      [0.78, '#100836', 0.14],
      [1, '#070514', 0],
    ]) +
    round('paper', 3.4, [
      [0.3, '#dec2ff'],
      [0.42, '#eee2ff'],
      [0.58, '#f5f4fa'],
      [1, '#ffffff'],
    ]) +
    `<mask id="fall" maskUnits="userSpaceOnUse" x="0" y="0" width="${CANVAS}" height="${CANVAS}">` +
    `<rect width="${CANVAS}" height="${CANVAS}" fill="#fff"/>` +
    `<path fill="#000" filter="url(#fine)" d="${ring(1.06)}"/>` +
    `</mask>` +
    blur('soft', 0.16) +
    blur('halo', 0.085) +
    blur('fine', 0.014) +
    `<filter id="shade" x="-20%" y="-20%" width="140%" height="140%">` +
    `<feDropShadow dx="0" dy="${n(size * 0.04)}" stdDeviation="${n(size * 0.06)}" flood-color="#050312" flood-opacity=".75"/>` +
    `</filter>`;

  const sheetsSvg = sheets
    .map((s, i) => drawSheet(s, i === sheets.length - 1, sheets.length - 1 - i))
    .join('');

  const art =
    `<rect width="${CANVAS}" height="${CANVAS}" fill="url(#glow)"/>` +
    `<g fill="none" stroke-linecap="round">` +
    `<g filter="url(#soft)">${threads(14, 1.55, 2.8, 0.36, 0.62, 'cool')}${threads(12, 1.25, 2.05, 0.25, 0.72, 'hot')}</g>` +
    `<path filter="url(#halo)" stroke="url(#band)" stroke-width="${n(size * 0.36)}" d="${ring(1.15)}"/>` +
    `<path filter="url(#fine)" stroke="url(#band)" stroke-width="${n(size * 0.11)}" d="${ring(1.12)}"/>` +
    `</g>` +
    `<path fill="#03020a" d="${ring(1.01)}"/>` +
    `<path fill="none" stroke="url(#band)" stroke-width="${n(size * 0.055)}" d="${ring(1.03)}"/>` +
    `<g filter="url(#shade)">${sheetsSvg}</g>`;

  return {
    defs,
    art,
    bounds: {
      minX: Math.round(minX),
      minY: Math.round(minY),
      maxX: Math.round(maxX),
      maxY: Math.round(maxY),
    },
  };
}

const svg = (defs, body) =>
  `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${CANVAS} ${CANVAS}"><defs>${defs}</defs>${body}</svg>\n`;
const save = (name, content) =>
  writeFileSync(new URL(`../public/${name}`, import.meta.url), content);

const icon = scene({
  cx: 468,
  cy: 452,
  size: 134,
  turn: 0.28,
  angle: 3.9,
  pitch: 0.14,
  gap: 0.48,
  width: 1.4,
  height: 1.5,
  count: 2,
  seed: 42,
});

const sky = `<rect width="${CANVAS}" height="${CANVAS}" fill="#070514"/>`;
const rim =
  '<linearGradient id="rim" x2="0" y2="1">' +
  '<stop stop-color="#8b90a4" stop-opacity=".75"/>' +
  '<stop offset=".45" stop-color="#2f3242" stop-opacity=".85"/>' +
  '<stop offset="1" stop-color="#51566a" stop-opacity=".75"/>' +
  '</linearGradient>';
const frame = 'x="38" y="38" width="948" height="948" rx="214"';

save(
  'icon.svg',
  svg(
    `${icon.defs}${rim}<clipPath id="box"><rect ${frame}/></clipPath>`,
    `<g clip-path="url(#box)">${sky}${icon.art}</g>` +
      `<rect ${frame} fill="none" stroke="url(#rim)" stroke-width="12"/>`,
  ),
);
// Full-bleed square without corners or border for maskable icons and apple-touch-icon.
save('../scripts/icon-full.svg', svg(icon.defs, sky + icon.art));
console.log('Generated icon.svg and scripts/icon-full.svg; sheet bounds:', icon.bounds);
