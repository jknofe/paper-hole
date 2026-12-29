/**
 * Draws public/icon.svg and public/space.svg: documents on a spiral around a
 * black hole. Run by hand: node scripts/make-art.mjs. The PNG icons in public/
 * are screenshots of the icons in a browser.
 *
 * The documents come in from outside the picture at 10 o'clock and go around
 * twice. The icon shows 16, the wide space.svg has more on the way in.
 *
 * Lengths are in radii of the hole. Outside of ISCO, the last stable orbit at 3,
 * the documents drift inwards slowly. Inside they fall on the exact path of a
 * free fall from there, r = 6M / (1 + 12 / phi^2), Mummery & Balbus 2022,
 * arXiv:2209.03579. What orbits is not stretched towards the hole but along its
 * path, into a thin stream. The amount is the tide, 1 + (TIDE / r)^3, at each
 * point of a document, which gets narrower by the same factor. Seen from outside
 * nothing crosses the edge: the last document ends in a line that fades there.
 * Shape and colours of the hole, the gas and the jet follow the ESO picture
 * "Anatomy of a black hole".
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
   * The edge of the hole in a direction. The far side of the disk is bent up over
   * the hole, the near side passes in front of it, so it looks cut off below.
   */
  const edge = (c, s) => {
    const [half, power] = s < 0 ? [0.88, 2] : [0.54, 2.7];
    return (Math.abs(c) ** power + Math.abs(s / half) ** power) ** (-1 / power);
  };
  /**
   * A point of the plane on the picture, with a little perspective. Close to the
   * hole its light is bent outwards, so that r = 1 is the edge all around.
   */
  const project = ([x, y]) => {
    const near = 1 / (1 - (y * Math.sqrt(1 - TILT ** 2)) / EYE);
    const [px, py] = [x * near, y * near * TILT];
    const [r, flat] = [Math.hypot(x, y), Math.hypot(px, py)];
    const bent = size * (1 + (edge(px / flat, py / flat) / flat - 1 / r) * r ** 0.4);
    return [cx + bent * (px * cos - py * sin), cy + bent * (px * sin + py * cos)];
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

  // Glowing gas: threads that fall inwards, brighter close to the hole.
  const threads = (count, from, to, width, opacity, paint, fall = 0.2) =>
    Array.from({ length: count }, () => {
      const r0 = from + (to - from) * rand() ** 1.5;
      const [a0, length] = [rand() * 7, 0.6 + rand() * 1.9];
      const points = Array.from({ length: 18 }, (_, i) => {
        const rr = Math.max(1.03, r0 * (1 - (fall * i) / 17));
        return [rr * Math.cos(a0 + (length * i) / 17), rr * Math.sin(a0 + (length * i) / 17)];
      });
      const shade = opacity * (0.35 + 0.65 * rand()) * (1 - (0.6 * (r0 - from)) / (to - from));
      return `<path stroke="url(#${paint})" stroke-width="${n(size * width * (0.3 + rand()))}" opacity="${shade.toFixed(2)}" d="${path(points, false)}"/>`;
    }).join('');
  const ring = (radius) =>
    path(Array.from({ length: 120 }, (_, i) => [radius * Math.cos((i * Math.PI) / 60), radius * Math.sin((i * Math.PI) / 60)]));

  /** A place on the picture: across the disk and down, before it is turned. */
  const at = (dx, dy) => [n(cx + size * (dx * cos - dy * sin)), n(cy + size * (dx * sin + dy * cos))];
  const line = (id, [x1, y1], [x2, y2], stops) =>
    `<linearGradient id="${id}" gradientUnits="userSpaceOnUse" x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}">${colors(stops)}</linearGradient>`;
  const round = (id, radius, stops) =>
    `<radialGradient id="${id}" gradientUnits="userSpaceOnUse" cx="${n(cx)}" cy="${n(cy)}" r="${n(size * radius)}">${colors(stops)}</radialGradient>`;
  const colors = (stops) =>
    stops.map(([at, color, opacity = 1]) => `<stop offset="${at}" stop-color="${color}"${opacity < 1 ? ` stop-opacity="${opacity}"` : ''}/>`).join('');
  const blur = (id, by) =>
    `<filter id="${id}" x="-30%" y="-30%" width="160%" height="160%"><feGaussianBlur stdDeviation="${n(size * by)}"/></filter>`;

  // The jet leaves at the pole, at a right angle to the disk.
  const jet = (width, rough) => {
    const side = (sign) =>
      Array.from({ length: 41 }, (_, i) => {
        const up = (i / 40) ** 1.5 * 14;
        const flare = 0.42 * Math.exp(-up / 0.16);
        return at(0.12 + sign * (flare + width * (1 + 0.1 * up) * (1 + rough * (rand() - 0.5))), -0.84 - up).join(' ');
      });
    return `M${side(-1).join('L')}L${side(1).reverse().join('L')}Z`;
  };

  const defs =
    // From the far side of the disk to the near one: blue, white, yellow, red.
    line('band', at(0, -1), at(0, 0.95), [[0, '#dfeaff'], [0.4, '#fff6d8'], [0.62, '#ffe680'], [0.8, '#ffc91f'], [1, '#ff9a0a']]) +
    line('hot', at(0, -1.5), at(0, 1.3), [[0, '#2f7fe0'], [0.3, '#a9ccff'], [0.48, '#fff2cf'], [0.68, '#ffc02e'], [1, '#ff6a12']]) +
    line('cool', at(0, -2.3), at(0, 2.4), [[0, '#2458b8'], [0.3, '#5c78c8'], [0.46, '#b0707c'], [0.62, '#e0480f'], [1, '#8a0f04']]) +
    round('glow', 7, [[0, '#a01206', 0.55], [0.45, '#5c0805', 0.4], [1, '#2a0304', 0]]) +
    // Light from close to the edge arrives dimmer and redder.
    round('paper', 4, [[0.27, '#ffc58a'], [0.35, '#ffe6c4'], [0.5, '#f6f4f2'], [1, '#fbfafa']]) +
    line('beam', at(0.12, -0.8), at(0.12, -8), [[0, '#fff', 0.95], [0.2, '#ffe9e4', 0.9], [0.45, '#ff8a70', 0.7], [1, '#d01c0c', 0]]) +
    line('fire', at(0.12, -0.8), at(0.12, -9), [[0, '#ffb8d8', 0.5], [0.3, '#ff4a2a', 0.8], [1, '#b01008', 0]]) +
    `<mask id="fall" maskUnits="userSpaceOnUse" x="-999" y="-999" width="9999" height="9999"><path fill="#fff" d="M-999-999H9999V9999H-999Z"/><path filter="url(#fine)" d="${ring(1.12)}"/></mask>` +
    blur('soft', 0.16) + blur('fine', 0.014) + blur('halo', 0.09) +
    `<filter id="shade"><feDropShadow dx="0" dy="${n(size * 0.03)}" stdDeviation="${n(size * 0.05)}" flood-color="#0f0302" flood-opacity=".75"/></filter>`;

  const art =
    `<path fill="url(#glow)" d="M-999-999H9999V9999H-999Z"/>` +
    `<g fill="none" stroke-linecap="round">` +
    `<g filter="url(#soft)">${threads(34, 2, 5, 0.42, 0.42, 'cool')}${threads(20, 1.4, 2.4, 0.3, 0.55, 'hot')}</g>` +
    `<path filter="url(#halo)" stroke="#86aef5" stroke-opacity=".16" stroke-width="${n(size * 0.6)}" d="${path(middle.filter((_, i) => i % 40 === 0 && i > 1200), false)}"/>` +
    `<g filter="url(#fine)">${threads(110, 1.9, 5, 0.035, 0.75, 'cool')}${threads(130, 1.35, 2.7, 0.04, 0.95, 'hot')}</g>` +
    `<path filter="url(#halo)" stroke="url(#band)" stroke-width="${n(size * 0.3)}" d="${ring(1.12)}"/>` +
    `<path filter="url(#fine)" stroke="url(#band)" stroke-width="${n(size * 0.1)}" d="${ring(1.16)}"/>` +
    `<g filter="url(#fine)">${threads(30, 1.08, 1.4, 0.05, 0.9, 'band', 0.06)}</g></g>` +
    `<g filter="url(#shade)">${sheets.map((s, i) => draw(s, i === sheets.length - 1)).join('')}</g>` +
    `<path filter="url(#halo)" fill="url(#fire)" d="${jet(0.09, 0.8)}"/><path filter="url(#fine)" fill="url(#fire)" d="${jet(0.05, 1.6)}"/><path filter="url(#fine)" fill="url(#beam)" d="${jet(0.022, 0.3)}"/>` +
    `<path stroke="url(#band)" stroke-width="${n(size * 0.05)}" d="${ring(1)}"/>`;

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

const icon = scene({ cx: 490, cy: 600, size: 97, turn: 0.26, angle: 3.75, join: 10.86, open: 1.3, pitch: 0.07, gap: 0.48, width: 1.06, height: 1.5, count: 16, seed: 7 });
const sky = `<path fill="#0a0304" d="M0 0H1024V1024H0Z"/><g fill="#fff">${stars(70, 1024, 1024, icon.rand)}</g>`;
const rim = '<linearGradient id="rim" x2="0" y2="1"><stop stop-color="#8d9098"/><stop offset=".4" stop-color="#3a3c44"/><stop offset="1" stop-color="#55575f"/></linearGradient>';
const box = 'x="38" y="38" width="948" height="948" rx="214"';
save('icon.svg', svg(1024, 1024, `${icon.defs}${rim}<clipPath id="box"><rect ${box}/></clipPath>`,
  `<g clip-path="url(#box)">${sky}${icon.art}</g><rect ${box} fill="none" stroke="url(#rim)" stroke-width="12"/>`));
// Without corners, for systems that cut their own: the source of icon-full-512.png.
save('../scripts/icon-full.svg', svg(1024, 1024, icon.defs, sky + icon.art));

const space = scene({ cx: 1200, cy: 750, size: 108, turn: 0.22, angle: 3.75, join: 10.86, open: 1.3, pitch: 0.07, gap: 0.24, width: 0.8, height: 1.02, count: 38, seed: 11 });
save('space.svg', svg(2400, 1500, space.defs,
  `<path fill="#0a0304" d="M0 0H2400V1500H0Z"/><g fill="#fff">${stars(260, 2400, 1500, space.rand)}</g>${space.art}`));
