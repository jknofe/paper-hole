/**
 * Pure seeded SVG generator for the PaperHole black hole background and the
 * sucked-in document spiral adapted to the mockup's locked viewing geometry
 * (+18° clockwise tilt, ry / rx = 0.265 inclination).
 *
 * No DOM globals are used so the module runs identically in Svelte and Vitest.
 */

export const VIEWBOX_WIDTH = 1600;
export const VIEWBOX_HEIGHT = 1200;
export const SYS_CX = 800;
export const SYS_CY = 600;
export const SYS_TILT_DEG = 18;
export const DISK_INCLINATION = 0.265;
export const DISK_CY = 610;
export const BH_CX = 800;
export const BH_CY = 582;
export const BH_R = 134;
export const DEFAULT_BLUR = 1.5;

export const DISK_BLUR_IDS = [
  'disk-back-group',
  'arch-plasma-group',
  'disk-front-group',
] as const;

export const JET_BLUR_IDS = ['jet-upper-group', 'jet-lower-group'] as const;

// Orbital physics constants from scripts/make-art.mjs.
const COS_ELEV = Math.sqrt(1 - DISK_INCLINATION * DISK_INCLINATION);
const EYE = 28;
const ISCO = 3;
const TIDE = 2.5;
const END = 1.15;

export interface BlackHolePalette {
  innerCream: string;
  innerGold: string;
  midOrange: string;
  midCoral: string;
  outerMag: string;
  outerViolet: string;
  outerCobalt: string;
  jetCore: string;
  jetCyan: string;
  jetCobalt: string;
  jetViolet: string;
  dustDark: string;
}

export interface BlackHoleScene {
  seed: number;
  blur: number;
  palette: BlackHolePalette;
  body: string;
  svg: string;
  docCounts: {
    back: number;
    front: number;
    total: number;
  };
}

// ============================================================================
// 1. DETERMINISTIC PRNG, RESEEDING & COLOR HELPERS
// ============================================================================

export function mulberry32(seed: number): () => number {
  let a = seed >>> 0;
  return () => {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/**
 * Returns a non-zero 24-bit seed guaranteed to differ from `previous`.
 */
export function nextSeed(
  previous: number,
  random: () => number = Math.random,
): number {
  const prev = previous >>> 0;
  const raw = Math.min(0xfffffd, Math.max(0, Math.floor(random() * 0xfffffe)));
  let candidate = (raw + 1) >>> 0;
  if (candidate === prev) {
    candidate = ((prev % 0xfffffe) + 1) >>> 0;
  }
  return candidate;
}

/**
 * True when a completed search represents a new trimmed query distinct from
 * the previously listed query. Initial load (`previousQuery === null`) does not
 * trigger an extra reseed.
 */
export function shouldReseed(
  previousQuery: string | null,
  nextQuery: string,
): boolean {
  return previousQuery !== null && nextQuery.trim() !== previousQuery.trim();
}

function clamp(v: number, min: number, max: number): number {
  return v < min ? min : v > max ? max : v;
}

function wrapHue(h: number): number {
  return ((h % 360) + 360) % 360;
}

function hslBright(h: number, s: number, l: number): string {
  const hh = Math.round(wrapHue(h));
  const ss = Math.round(clamp(s, 88, 100));
  const ll = Math.round(clamp(l, 56, 84));
  return `hsl(${hh}, ${ss}%, ${ll}%)`;
}

function hslHot(h: number, s: number, l: number): string {
  const hh = Math.round(wrapHue(h));
  const ss = Math.round(clamp(s, 92, 100));
  const ll = Math.round(clamp(l, 84, 97));
  return `hsl(${hh}, ${ss}%, ${ll}%)`;
}

function varRange(
  rng: () => number,
  base: number,
  pct: number,
  isBase: boolean,
): number {
  if (isBase) return base;
  return base * (1 - pct + rng() * 2 * pct);
}

function smooth(from: number, to: number, value: number): number {
  const x = clamp((value - from) / (to - from), 0, 1);
  return x * x * (3 - 2 * x);
}

const fmt1 = (v: number): string => String(Math.round(v * 10) / 10);

function tag(
  name: string,
  attrs: Record<string, string | number>,
  children = '',
): string {
  let out = `<${name}`;
  for (const key in attrs) {
    if (Object.prototype.hasOwnProperty.call(attrs, key)) {
      out += ` ${key}="${attrs[key]}"`;
    }
  }
  return children ? `${out}>${children}</${name}>` : `${out}/>`;
}

// ============================================================================
// 2. TAPERED VARIABLE-WIDTH RIBBON GEOMETRY ENGINE
// ============================================================================

type Point = readonly [number, number];

function makeTaperedRibbon(points: Point[], widths: number[] | number): string {
  const n = points.length;
  if (n < 2) return '';

  const left: [number, number][] = new Array(n);
  const right: [number, number][] = new Array(n);

  for (let i = 0; i < n; i++) {
    const w = Math.max(0.28, Array.isArray(widths) ? widths[i] : widths);
    const halfW = w * 0.5;

    const pPrev = points[i === 0 ? 0 : i - 1];
    const pNext = points[i === n - 1 ? n - 1 : i + 1];
    let tx = pNext[0] - pPrev[0];
    let ty = pNext[1] - pPrev[1];
    const len = Math.hypot(tx, ty) || 1;
    tx /= len;
    ty /= len;

    const nx = -ty;
    const ny = tx;
    left[i] = [points[i][0] + nx * halfW, points[i][1] + ny * halfW];
    right[i] = [points[i][0] - nx * halfW, points[i][1] - ny * halfW];
  }

  let d = `M ${left[0][0].toFixed(1)} ${left[0][1].toFixed(1)}`;
  for (let i = 1; i < n - 1; i++) {
    const mx = (left[i][0] + left[i + 1][0]) * 0.5;
    const my = (left[i][1] + left[i + 1][1]) * 0.5;
    d += ` Q ${left[i][0].toFixed(1)} ${left[i][1].toFixed(1)} ${mx.toFixed(1)} ${my.toFixed(1)}`;
  }
  d += ` L ${left[n - 1][0].toFixed(1)} ${left[n - 1][1].toFixed(1)}`;

  for (let i = n - 2; i >= 1; i--) {
    const mx = (right[i][0] + right[i - 1][0]) * 0.5;
    const my = (right[i][1] + right[i - 1][1]) * 0.5;
    d += ` Q ${right[i][0].toFixed(1)} ${right[i][1].toFixed(1)} ${mx.toFixed(1)} ${my.toFixed(1)}`;
  }
  d += ` L ${right[0][0].toFixed(1)} ${right[0][1].toFixed(1)} Z`;
  return d;
}

function makeNeedleWidths(
  n: number,
  wMid: number,
  tipStart: number,
  tipEnd: number,
  rippleAmp: number,
  phase: number,
): number[] {
  const ws = new Array<number>(n);
  for (let i = 0; i < n; i++) {
    const t = i / (n - 1);
    const inv = 1 - t;
    let w = inv * inv * tipStart + 2 * inv * t * wMid + t * t * tipEnd;
    if (rippleAmp > 0) {
      w *= 1 + rippleAmp * Math.sin(t * Math.PI * 3 + phase);
    }
    ws[i] = Math.max(0.28, w);
  }
  return ws;
}

// ============================================================================
// 3. FIXED UNBLURRED BACKGROUND DATA (STARS & EINSTEIN ARCS)
// ============================================================================

interface StarDatum {
  x: string;
  y: string;
  r: string;
  fill: string;
  op: string;
}

const STAR_TINTS = [
  '#ffffff',
  '#eef6ff',
  '#d4ebff',
  '#fff4da',
  '#ffe6c7',
  '#e5dcff',
];

const FIXED_STARS: StarDatum[] = (() => {
  const rng = mulberry32(904217);
  const stars: StarDatum[] = [];
  for (let i = 0; i < 180; i++) {
    const sx = rng() * VIEWBOX_WIDTH;
    const sy = rng() * VIEWBOX_HEIGHT;
    const dx = sx - BH_CX;
    const dy = sy - BH_CY;
    if (dx * dx + dy * dy < 165 * 165) continue;
    const mag = Math.pow(rng(), 2.8);
    stars.push({
      x: sx.toFixed(1),
      y: sy.toFixed(1),
      r: (0.45 + mag * 1.35).toFixed(2),
      fill: STAR_TINTS[Math.floor(rng() * STAR_TINTS.length)],
      op: (0.28 + mag * 0.7).toFixed(2),
    });
  }
  return stars;
})();

// Deterministic bleed stars outside [0, 1600] x [0, 1200] so wide/tall
// viewports and the 300px sidebar area never show empty black borders.
const BLEED_STARS: StarDatum[] = (() => {
  const rng = mulberry32(904218);
  const stars: StarDatum[] = [];
  const minX = -1000;
  const maxX = 2600;
  const minY = -600;
  const maxY = 1800;
  for (let i = 0; i < 180 && stars.length < 140; i++) {
    const sx = minX + rng() * (maxX - minX);
    const sy = minY + rng() * (maxY - minY);
    if (sx >= 0 && sx <= VIEWBOX_WIDTH && sy >= 0 && sy <= VIEWBOX_HEIGHT) {
      continue;
    }
    const mag = Math.pow(rng(), 2.8);
    stars.push({
      x: sx.toFixed(1),
      y: sy.toFixed(1),
      r: (0.45 + mag * 1.35).toFixed(2),
      fill: STAR_TINTS[Math.floor(rng() * STAR_TINTS.length)],
      op: (0.24 + mag * 0.65).toFixed(2),
    });
  }
  return stars;
})();

const FIXED_EINSTEIN_ARCS = [
  { d: 'M 472 505 A 340 340 0 0 1 548 320', sw: 0.95, op: 0.28 },
  { d: 'M 505 552 A 305 305 0 0 1 572 365', sw: 0.7, op: 0.22 },
  { d: 'M 1030 330 A 315 315 0 0 1 1106 456', sw: 0.9, op: 0.25 },
  { d: 'M 1068 362 A 345 345 0 0 1 1132 496', sw: 0.65, op: 0.2 },
  { d: 'M 578 796 A 290 290 0 0 0 706 854', sw: 0.75, op: 0.2 },
  { d: 'M 912 836 A 282 282 0 0 0 1022 776', sw: 0.75, op: 0.2 },
];

// ============================================================================
// 4. DOCUMENT SPIRAL PHYSICS & PAGE FACES (ADAPTED FROM scripts/make-art.mjs)
// ============================================================================

/**
 * Projects a point in the orbital disk plane (units of BH_R) into the local
 * coordinate system of `#bh-system` (before its +18° clockwise rotation).
 */
export function projectDiskPoint([x, y]: readonly [number, number]): [
  number,
  number,
] {
  const near = 1 / (1 - (y * COS_ELEV) / EYE);
  return [
    SYS_CX + x * BH_R * near,
    DISK_CY + y * BH_R * DISK_INCLINATION * near,
  ];
}

const drift = (r: number, pitch: number): number =>
  pitch * r +
  (r < ISCO
    ? 2 * Math.SQRT2 * r * r * Math.pow(1 / (2 * r) - 1 / (2 * ISCO), 1.5)
    : 0);

const stretch = (r: number): number => 1 + Math.pow(TIDE / r, 3);

type Poly = [number, number][];
type FaceLayer = [string, Poly[]];

const rect = (x0: number, x1: number, y: number, h: number): Poly => [
  [x0, y],
  [x1, y],
  [x1, y + h],
  [x0, y + h],
];
const rows = (
  x: number,
  ends: number[],
  y: number,
  step: number,
  h = 0.03,
): Poly[] => ends.map((end, i) => rect(x, end, y + i * step, h));
const disc = (
  x: number,
  y: number,
  r: number,
  from = 0,
  to = 1,
): Poly => [
  ...(to - from < 1 ? ([[x, y]] as Poly) : []),
  ...Array.from({ length: 17 }, (_, i): [number, number] => {
    const a = 2 * Math.PI * (from + ((to - from) * i) / 16);
    return [x + r * Math.sin(a), y - r * 0.72 * Math.cos(a)];
  }),
];
const strokePoly = (points: Poly, h: number): Poly => [
  ...points,
  ...points.map(([x, y]): [number, number] => [x, y + h]).reverse(),
];
const checkBox = (x: number, y: number): Poly[] => [
  rect(x, x + 0.12, y, 0.08),
  rect(x + 0.025, x + 0.095, y + 0.017, 0.046),
];

const INK = '#7d828e';
const PALE = '#c9cdd8';
const BLUE = '#3f74b5';
const INDIGO = '#4d50ae';
const VIOLET = '#7b55b8';
const PLUM = '#97508f';
const TEAL = '#2f8a8c';
const GREEN = '#4d8c60';
const RED = '#b25260';

const FACES: FaceLayer[][] = [
  // Text (used for the innermost plunging page)
  [
    [BLUE, [rect(0.14, 0.56, 0.16, 0.055)]],
    [
      INK,
      rows(0.14, [0.88, 0.8, 0.88, 0.74, 0.88, 0.84, 0.56], 0.34, 0.083, 0.032),
    ],
  ],
  // Invoice: table and total
  [
    [
      TEAL,
      [
        rect(0.12, 0.5, 0.09, 0.07),
        rect(0.1, 0.9, 0.32, 0.075),
        rect(0.52, 0.9, 0.8, 0.09),
      ],
    ],
    [
      INK,
      [
        ...rows(0.14, [0.52, 0.46, 0.56, 0.4], 0.45, 0.08),
        ...rows(0.7, [0.86, 0.86, 0.86, 0.86], 0.45, 0.08),
      ],
    ],
    [
      PALE,
      [
        ...rows(0.12, [0.46, 0.36], 0.19, 0.05, 0.025),
        rect(0.1, 0.9, 0.765, 0.012),
      ],
    ],
  ],
  // Bar chart
  [
    [
      INDIGO,
      [
        rect(0.12, 0.6, 0.1, 0.055),
        ...(
          [
            [0.15, 0.42],
            [0.45, 0.3],
            [0.6, 0.55],
          ] as [number, number][]
        ).map(([x, y]) => rect(x, x + 0.13, y, 0.7 - y)),
      ],
    ],
    [
      VIOLET,
      (
        [
          [0.3, 0.52],
          [0.75, 0.38],
        ] as [number, number][]
      ).map(([x, y]) => rect(x, x + 0.13, y, 0.7 - y)),
    ],
    [INK, [rect(0.12, 0.9, 0.7, 0.018), ...rows(0.14, [0.86, 0.62], 0.8, 0.075)]],
  ],
  // Letter: sender, address, text and signature
  [
    [
      PLUM,
      [
        rect(0.12, 0.42, 0.07, 0.04),
        strokePoly(
          [
            [0.14, 0.87],
            [0.2, 0.81],
            [0.25, 0.89],
            [0.3, 0.83],
            [0.35, 0.87],
            [0.4, 0.84],
            [0.52, 0.85],
          ],
          0.024,
        ),
      ],
    ],
    [
      INK,
      [
        ...rows(0.12, [0.48, 0.4, 0.44], 0.19, 0.055),
        ...rows(0.12, [0.88, 0.84, 0.88, 0.62], 0.47, 0.072),
      ],
    ],
    [PALE, [rect(0.55, 0.88, 0.38, 0.025)]],
  ],
  // Photo with a caption
  [
    ['#8fb8e8', [rect(0.1, 0.9, 0.25, 0.47)]],
    ['#f2c879', [disc(0.71, 0.36, 0.09)]],
    [
      '#5b5f9e',
      [
        [
          [0.1, 0.72],
          [0.1, 0.57],
          [0.33, 0.39],
          [0.5, 0.57],
          [0.65, 0.48],
          [0.9, 0.65],
          [0.9, 0.72],
        ],
      ],
    ],
    [INK, [rect(0.12, 0.55, 0.11, 0.05), ...rows(0.12, [0.88, 0.7], 0.79, 0.07)]],
  ],
  // Two columns
  [
    [
      RED,
      [
        rect(0.1, 0.65, 0.08, 0.085),
        rect(0.1, 0.46, 0.27, 0.03),
        rect(0.54, 0.9, 0.27, 0.03),
      ],
    ],
    [
      INK,
      [
        ...rows(0.1, [0.46, 0.43, 0.46, 0.4, 0.46, 0.44, 0.3], 0.36, 0.08),
        ...rows(0.54, [0.9, 0.86, 0.9, 0.9, 0.82, 0.9, 0.78], 0.36, 0.08),
      ],
    ],
  ],
  // Form with check boxes
  [
    [
      GREEN,
      [
        rect(0.12, 0.6, 0.09, 0.06),
        ...[0.34, 0.66].map((y) => rect(0.15, 0.23, y + 0.012, 0.056)),
      ],
    ],
    [
      INK,
      [
        ...[0.23, 0.34, 0.45, 0.66].flatMap((y) => checkBox(0.13, y)),
        ...[0.88, 0.7, 0.82, 0.74].map((end, i) =>
          rect(0.32, end, [0.255, 0.365, 0.475, 0.685][i], 0.03),
        ),
      ],
    ],
    [PALE, rows(0.12, [0.88, 0.88], 0.82, 0.09, 0.018)],
  ],
  // Pie chart with a legend
  [
    [VIOLET, [disc(0.5, 0.46, 0.33, 0, 0.45), rect(0.18, 0.27, 0.75, 0.05)]],
    [BLUE, [disc(0.5, 0.46, 0.33, 0.45, 0.75), rect(0.18, 0.27, 0.83, 0.05)]],
    [
      '#62b5b0',
      [disc(0.5, 0.46, 0.33, 0.75, 1), rect(0.18, 0.27, 0.91, 0.05)],
    ],
    [
      INK,
      [rect(0.14, 0.62, 0.09, 0.055), ...rows(0.34, [0.8, 0.68, 0.74], 0.76, 0.08)],
    ],
  ],
  // Receipt: a narrow strip with a bar code
  [
    [
      PALE,
      [
        rect(0.19, 0.22, 0.04, 0.92),
        rect(0.78, 0.81, 0.24, 0.72),
        ...rows(0.28, [0.4, 0.4], 0.56, 0.075, 0.012),
        ...rows(0.44, [0.56, 0.56], 0.56, 0.075, 0.012),
        ...rows(0.6, [0.72, 0.72], 0.56, 0.075, 0.012),
      ],
    ],
    [
      INK,
      [
        rect(0.32, 0.68, 0.08, 0.05),
        ...rows(0.28, [0.5, 0.56, 0.44, 0.52], 0.22, 0.078),
        ...rows(0.62, [0.72, 0.72, 0.72, 0.72], 0.22, 0.078),
        rect(0.28, 0.72, 0.64, 0.055),
      ],
    ],
    [
      '#2d2f3a',
      (
        [
          [0.28, 0.05],
          [0.36, 0.02],
          [0.41, 0.07],
          [0.51, 0.03],
          [0.57, 0.02],
          [0.62, 0.06],
          [0.7, 0.02],
        ] as [number, number][]
      ).map(([x, w]) => rect(x, x + w, 0.78, 0.14)),
    ],
  ],
  // Certificate with a border and a seal
  [
    [
      INDIGO,
      [
        [
          [0.06, 0.04],
          [0.67, 0.04],
          [0.94, 0.24],
          [0.94, 0.96],
          [0.06, 0.96],
          [0.06, 0.04],
          [0.11, 0.075],
          [0.11, 0.925],
          [0.89, 0.925],
          [0.89, 0.265],
          [0.65, 0.075],
          [0.11, 0.075],
        ],
        rect(0.24, 0.64, 0.19, 0.075),
      ],
    ],
    [
      INK,
      [
        rect(0.24, 0.76, 0.36, 0.03),
        rect(0.18, 0.82, 0.45, 0.03),
        rect(0.3, 0.7, 0.54, 0.03),
      ],
    ],
    [
      RED,
      [
        [
          [0.42, 0.74],
          [0.5, 0.76],
          [0.45, 0.89],
          [0.42, 0.85],
          [0.37, 0.88],
        ],
        [
          [0.5, 0.76],
          [0.58, 0.74],
          [0.63, 0.88],
          [0.58, 0.85],
          [0.55, 0.89],
        ],
      ],
    ],
    ['#d3a24c', [disc(0.5, 0.71, 0.13)]],
  ],
  // List with bullets
  [
    [
      PLUM,
      [
        rect(0.12, 0.6, 0.1, 0.065),
        ...[0.3, 0.43, 0.56, 0.69, 0.82].map((y) => disc(0.18, y + 0.022, 0.05)),
      ],
    ],
    [
      INK,
      [0.86, 0.66, 0.8, 0.72, 0.58].map((end, i) =>
        rect(0.3, end, 0.3 + i * 0.13, 0.042),
      ),
    ],
  ],
  // Line chart on a grid
  [
    [PALE, rows(0.14, [0.9, 0.9, 0.9], 0.3, 0.14, 0.01)],
    [
      INK,
      [
        rect(0.12, 0.6, 0.09, 0.055),
        rect(0.12, 0.15, 0.25, 0.47),
        rect(0.12, 0.9, 0.72, 0.016),
        ...rows(0.14, [0.84, 0.66], 0.81, 0.07),
      ],
    ],
    [
      TEAL,
      [
        strokePoly(
          [
            [0.17, 0.62],
            [0.32, 0.5],
            [0.46, 0.55],
            [0.6, 0.38],
            [0.74, 0.44],
            [0.89, 0.28],
          ],
          0.04,
        ),
      ],
    ],
    [
      VIOLET,
      [
        strokePoly(
          [
            [0.17, 0.67],
            [0.32, 0.63],
            [0.46, 0.66],
            [0.6, 0.57],
            [0.74, 0.6],
            [0.89, 0.52],
          ],
          0.028,
        ),
      ],
    ],
  ],
  // Profile: a coloured side bar with a portrait
  [
    ['#44477f', [rect(0.03, 0.36, 0.03, 0.94)]],
    [
      '#d9dcf2',
      [
        disc(0.195, 0.19, 0.12),
        ...rows(0.08, [0.31, 0.26, 0.29, 0.22], 0.42, 0.075, 0.025),
      ],
    ],
    [
      VIOLET,
      [rect(0.44, 0.69, 0.1, 0.065), rect(0.44, 0.7, 0.48, 0.035)],
    ],
    [
      INK,
      [
        ...rows(0.44, [0.9, 0.82, 0.88], 0.27, 0.065),
        ...rows(0.44, [0.9, 0.8, 0.9, 0.86, 0.7], 0.57, 0.072),
      ],
    ],
  ],
  // Cover of a report
  [
    [
      '#4a3f8f',
      [
        [
          [0.03, 0.02],
          [0.69, 0.02],
          [0.72, 0.22],
          [0.97, 0.24],
          [0.97, 0.6],
          [0.03, 0.6],
        ],
      ],
    ],
    [
      '#8d6fd0',
      [
        [
          [0.03, 0.6],
          [0.03, 0.46],
          [0.97, 0.3],
          [0.97, 0.6],
        ],
      ],
    ],
    [
      '#f4f2fc',
      [rect(0.12, 0.62, 0.13, 0.07), rect(0.12, 0.48, 0.235, 0.035)],
    ],
    [
      INK,
      [
        rect(0.12, 0.7, 0.68, 0.055),
        rect(0.12, 0.52, 0.77, 0.03),
        rect(0.12, 0.34, 0.89, 0.025),
      ],
    ],
  ],
  // Calendar with marked days
  [
    [RED, [rect(0.1, 0.62, 0.08, 0.09), rect(0.1, 0.9, 0.25, 0.05)]],
    [
      PALE,
      Array.from({ length: 20 }, (_, i) => i)
        .filter((i) => i !== 6 && i !== 13)
        .map((i) =>
          rect(
            0.1 + (i % 4) * 0.21,
            0.27 + (i % 4) * 0.21,
            0.36 + Math.floor(i / 4) * 0.115,
            0.085,
          ),
        ),
    ],
    [VIOLET, [rect(0.52, 0.69, 0.475, 0.085)]],
    [TEAL, [rect(0.31, 0.48, 0.705, 0.085)]],
  ],
  // Flow diagram
  [
    [
      INK,
      [
        rect(0.12, 0.6, 0.08, 0.05),
        rect(0.485, 0.515, 0.34, 0.12),
        rect(0.235, 0.765, 0.52, 0.022),
        rect(0.235, 0.265, 0.542, 0.1),
        rect(0.735, 0.765, 0.542, 0.1),
        ...rows(0.14, [0.86, 0.6], 0.83, 0.07),
      ],
    ],
    [BLUE, [rect(0.27, 0.73, 0.22, 0.12)]],
    [TEAL, [rect(0.09, 0.43, 0.64, 0.12)]],
    [VIOLET, [rect(0.57, 0.91, 0.64, 0.12)]],
  ],
];

interface SpiralPoint {
  r: number;
  phi: number;
  out: number;
  ahead: number;
}

interface RenderedDoc {
  yMid: number;
  markup: string;
}

function buildDocumentSpiral(): { backDocs: string; frontDocs: string; back: number; front: number } {
  const pitch = 0.135;
  const width = 0.5;
  const height = 0.66;
  const gap = 0.34;
  const count = 56;

  let r = END;
  let phi = 3.75; // Tapered plunging tip approaches monotonically on the left limb.

  const walk = (material: number): SpiralPoint[] => {
    const steps = 160;
    const points: SpiralPoint[] = [];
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
  };

  const toPath = (points: Point[], close = true): string =>
    `M${points.map((p) => projectDiskPoint(p).map(fmt1).join(' ')).join('L')}${close ? 'Z' : ''}`;

  const backList: RenderedDoc[] = [];
  const frontList: RenderedDoc[] = [];

  for (let i = 0; i < count; i++) {
    const isLast = i === 0;
    const points = walk(height).reverse();
    const at = (x: number, y: number): [number, number] => {
      const t = clamp(y, 0, 1) * (points.length - 1);
      const idx = Math.min(points.length - 2, Math.floor(t));
      const frac = t - idx;
      const p0 = points[idx];
      const p1 = points[idx + 1];
      const rr = p0.r + (p1.r - p0.r) * frac;
      const pp = p0.phi + (p1.phi - p0.phi) * frac;
      const out = p0.out + (p1.out - p0.out) * frac;
      const ahead = p0.ahead + (p1.ahead - p0.ahead) * frac;
      const thin = isLast ? 0.2 + 0.8 * (1 - smooth(0.1, 0.75, y)) : 1;
      const across = (((x - 0.5) * width) / stretch(rr)) * thin;
      const dr = out * across;
      const dt = ahead * across;
      const c = Math.cos(pp);
      const s = Math.sin(pp);
      return [(rr + dr) * c - dt * s, (rr + dr) * s + dt * c];
    };

    const along = (
      x: number,
      from: number,
      to: number,
      steps = isLast ? 90 : 20,
    ): Point[] =>
      Array.from({ length: steps + 1 }, (_, k) =>
        at(x, from + ((to - from) * k) / steps),
      );

    const outline: Point[] = [
      at(0.07, 0),
      at(0.7, 0),
      at(1, 0.22),
      ...along(1, 0.22, 0.95),
      at(0.98, 0.985),
      at(0.93, 1),
      at(0.07, 1),
      at(0.02, 0.985),
      ...along(0, 0.95, 0.05),
      at(0.02, 0.015),
    ];

    const shape = (poly: Poly): string =>
      toPath(
        poly.flatMap(([x, y], pi) => {
          const [x1, y1] = poly[(pi + 1) % poly.length];
          const steps = Math.max(
            1,
            Math.ceil(Math.abs(y1 - y) * (isLast ? 80 : 18)),
          );
          return Array.from({ length: steps }, (_, k) =>
            at(x + ((x1 - x) * k) / steps, y + ((y1 - y) * k) / steps),
          );
        }),
      );

    const face = FACES[i % FACES.length];
    const print = face
      .map(
        ([color, polys]) =>
          `<path fill="${color}" d="${polys.map(shape).join('')}"/>`,
      )
      .join('');
    const corner = `<path fill="#aeb3bd" d="${toPath([
      at(0.7, 0),
      at(0.72, 0.2),
      at(1, 0.22),
    ])}"/>`;
    const markup = `<g${isLast ? ' mask="url(#fall)"' : ''}><path fill="url(#paper)" d="${toPath(outline)}"/>${print}${corner}</g>`;

    const mid = at(0.5, 0.5);
    if (mid[1] < 0) {
      backList.push({ yMid: mid[1], markup });
    } else {
      frontList.push({ yMid: mid[1], markup });
    }

    if (i < count - 1) walk(gap);
  }

  backList.sort((a, b) => a.yMid - b.yMid);
  frontList.sort((a, b) => a.yMid - b.yMid);

  return {
    backDocs: backList.map((d) => d.markup).join(''),
    frontDocs: frontList.map((d) => d.markup).join(''),
    back: backList.length,
    front: frontList.length,
  };
}

// ============================================================================
// 5. MAIN PURE-SVG BLACK HOLE GENERATOR
// ============================================================================

export function generateBlackHole(
  seed: number,
  options: { blur?: number } = {},
): BlackHoleScene {
  const currentSeed = seed >>> 0;
  const isBase = currentSeed === 0;
  const blur = clamp(options.blur ?? DEFAULT_BLUR, 0, 15);
  const useBlur = blur > 0.01;
  const blurStr = useBlur ? blur.toFixed(1) : '0';
  const rng = mulberry32(isBase ? 20261230 : currentSeed);

  // Controlled ±30% Color Shifts (Bright & High-Saturated ONLY)
  const warmShift = isBase ? 0 : rng() * 108 - 54;
  const coolShift = isBase ? 0 : rng() * 108 - 54;
  const jetShift = isBase ? 0 : rng() * 108 - 54;

  const palette: BlackHolePalette = {
    innerCream: hslHot(46 + warmShift * 0.45, 100, 92),
    innerGold: hslBright(38 + warmShift * 0.65, 100, 66),
    midOrange: hslBright(22 + warmShift * 0.85, 100, 58),
    midCoral: hslBright(14 + warmShift, 100, 60),
    outerMag: hslBright(312 + coolShift * 0.9, 95, 62),
    outerViolet: hslBright(268 + coolShift, 95, 64),
    outerCobalt: hslBright(216 + coolShift * 0.85, 100, 62),
    jetCore: hslHot(198 + jetShift * 0.5, 100, 93),
    jetCyan: hslBright(195 + jetShift * 0.8, 100, 64),
    jetCobalt: hslBright(222 + jetShift * 0.9, 100, 64),
    jetViolet: hslBright(265 + jetShift, 98, 68),
    dustDark: '#09020c',
  };

  // Controlled ±30% Disk & Arch Variation (Tilt & Inclination LOCKED)
  const diskOuterRx = varRange(rng, 720, 0.14, isBase);
  const diskCountScale = varRange(rng, 1.0, 0.2, isBase);
  const diskWidthScale = varRange(rng, 1.0, 0.26, isBase);
  const diskSwirlPhase = isBase ? 0 : rng() * Math.PI * 2;
  const diskWaveScale = varRange(rng, 1.0, 0.26, isBase);
  const dopplerBoost = varRange(rng, 1.0, 0.26, isBase);
  const archHeightMul = varRange(rng, 1.0, 0.12, isBase);
  const dustWidthMul = varRange(rng, 1.0, 0.26, isBase);
  const dustPhase = isBase ? 0 : rng() * Math.PI * 2;

  // Controlled ±30% Narrow Jet Variation (20-28 filaments, ZERO circles)
  const jetUpperCount = isBase
    ? 24
    : Math.round(clamp(varRange(rng, 24, 0.2, false), 20, 28));
  const jetLowerCount = isBase
    ? 22
    : Math.round(clamp(varRange(rng, 22, 0.2, false), 20, 28));
  const jetTwistScale = varRange(rng, 1.0, 0.26, isBase);
  const jetWidthScale = clamp(varRange(rng, 1.0, 0.24, isBase), 0.76, 1.24);
  const jetSpreadScale = clamp(varRange(rng, 1.0, 0.22, isBase), 0.78, 1.18);
  const jetOpScale = clamp(varRange(rng, 1.0, 0.18, isBase), 0.82, 1.15);

  const stops = (list: [string, string, string?][]): string =>
    list
      .map(([offset, color, op]) =>
        tag('stop', {
          offset,
          'stop-color': color,
          ...(op !== undefined ? { 'stop-opacity': op } : {}),
        }),
      )
      .join('');

  // <defs>
  const defs =
    tag(
      'filter',
      {
        id: 'diskLightBlur',
        filterUnits: 'userSpaceOnUse',
        x: -100,
        y: 40,
        width: 1800,
        height: 1120,
        'color-interpolation-filters': 'sRGB',
      },
      tag('feGaussianBlur', {
        id: 'diskBlurNode',
        in: 'SourceGraphic',
        stdDeviation: blurStr,
        edgeMode: 'none',
      }),
    ) +
    tag(
      'filter',
      {
        id: 'jetLightBlur',
        filterUnits: 'userSpaceOnUse',
        x: 500,
        y: -480,
        width: 600,
        height: 2160,
        'color-interpolation-filters': 'sRGB',
      },
      tag('feGaussianBlur', {
        id: 'jetBlurNode',
        in: 'SourceGraphic',
        stdDeviation: blurStr,
        edgeMode: 'none',
      }),
    ) +
    tag(
      'filter',
      {
        id: 'docFadeBlur',
        filterUnits: 'userSpaceOnUse',
        x: BH_CX - BH_R * 2,
        y: BH_CY - BH_R * 2,
        width: BH_R * 4,
        height: BH_R * 4,
        'color-interpolation-filters': 'sRGB',
      },
      tag('feGaussianBlur', {
        in: 'SourceGraphic',
        stdDeviation: '8',
      }),
    ) +
    tag(
      'filter',
      { id: 'docShade', x: '-20%', y: '-20%', width: '140%', height: '140%' },
      tag('feDropShadow', {
        dx: 0,
        dy: 4,
        stdDeviation: 6,
        'flood-color': '#070418',
        'flood-opacity': '0.72',
      }),
    ) +
    tag(
      'radialGradient',
      {
        id: 'bgGrad',
        gradientUnits: 'userSpaceOnUse',
        cx: SYS_CX,
        cy: SYS_CY,
        r: 1184,
      },
      stops([
        ['0%', '#0d0718'],
        ['44%', '#05040c'],
        ['100%', '#020206'],
      ]),
    ) +
    tag(
      'radialGradient',
      { id: 'nebViolet', cx: '50%', cy: '50%', r: '50%' },
      stops([
        ['0%', palette.outerViolet, '0.18'],
        ['55%', palette.outerCobalt, '0.07'],
        ['100%', '#020206', '0'],
      ]),
    ) +
    tag(
      'radialGradient',
      { id: 'nebWarm', cx: '50%', cy: '50%', r: '50%' },
      stops([
        ['0%', palette.midOrange, '0.15'],
        ['55%', palette.outerMag, '0.06'],
        ['100%', '#020206', '0'],
      ]),
    ) +
    tag(
      'radialGradient',
      { id: 'ambientDiskGlow', cx: '46%', cy: '50%', r: '50%' },
      stops([
        ['18%', palette.innerGold, '0.45'],
        ['48%', palette.midOrange, '0.26'],
        ['76%', palette.outerViolet, '0.18'],
        ['100%', '#020206', '0'],
      ]),
    ) +
    tag(
      'radialGradient',
      { id: 'horizonGrad', cx: '50%', cy: '50%', r: '50%' },
      stops([
        ['0%', '#000000'],
        ['92%', '#000001'],
        ['98%', '#080402'],
        ['100%', '#180c04'],
      ]),
    ) +
    tag(
      'radialGradient',
      {
        id: 'paper',
        gradientUnits: 'userSpaceOnUse',
        cx: BH_CX,
        cy: BH_CY,
        r: (BH_R * 4.2).toFixed(1),
      },
      stops([
        ['24%', palette.innerCream],
        ['36%', '#ebe6f7'],
        ['55%', '#f4f3f8'],
        ['100%', '#fafafc'],
      ]),
    ) +
    tag(
      'linearGradient',
      { id: 'jetUpperGrad', x1: '50%', y1: '100%', x2: '50%', y2: '0%' },
      stops([
        ['0%', palette.jetCore, '0.96'],
        ['18%', palette.jetCyan, '0.88'],
        ['55%', palette.jetCobalt, '0.58'],
        ['86%', palette.jetViolet, '0.28'],
        ['100%', palette.jetViolet, '0'],
      ]),
    ) +
    tag(
      'linearGradient',
      { id: 'jetLowerGrad', x1: '50%', y1: '0%', x2: '50%', y2: '100%' },
      stops([
        ['0%', palette.jetCore, '0.90'],
        ['22%', palette.jetCyan, '0.76'],
        ['60%', palette.jetViolet, '0.42'],
        ['100%', palette.jetViolet, '0'],
      ]),
    ) +
    tag(
      'radialGradient',
      { id: 'fgStarGlow', cx: '50%', cy: '50%', r: '50%' },
      stops([
        ['0%', '#ffffff', '0.95'],
        ['38%', '#c8e4ff', '0.45'],
        ['100%', '#4c7dff', '0'],
      ]),
    ) +
    tag(
      'clipPath',
      { id: 'backDiskClip' },
      tag('rect', { x: -300, y: -300, width: 2200, height: 896 }),
    ) +
    tag(
      'clipPath',
      { id: 'frontDiskClip' },
      tag('rect', { x: -300, y: 590, width: 2200, height: 900 }),
    ) +
    tag(
      'mask',
      {
        id: 'fall',
        maskUnits: 'userSpaceOnUse',
        x: -1600,
        y: -1200,
        width: 4800,
        height: 3600,
      },
      tag('rect', {
        x: -1600,
        y: -1200,
        width: 4800,
        height: 3600,
        fill: '#fff',
      }) +
        tag('circle', {
          cx: BH_CX,
          cy: BH_CY,
          r: (BH_R * 1.07).toFixed(1),
          fill: '#000',
          filter: 'url(#docFadeBlur)',
        }),
    );

  // Deep space background with bleed rect + nebulae + unblurred starfield
  const bg =
    tag('rect', {
      x: -1600,
      y: -1200,
      width: 4800,
      height: 3600,
      fill: 'url(#bgGrad)',
    }) +
    tag('ellipse', {
      cx: 260,
      cy: 250,
      rx: 360,
      ry: 230,
      fill: 'url(#nebViolet)',
    }) +
    tag('ellipse', {
      cx: 1360,
      cy: 940,
      rx: 340,
      ry: 220,
      fill: 'url(#nebWarm)',
    }) +
    tag(
      'g',
      { id: 'bg-starfield' },
      FIXED_STARS.concat(BLEED_STARS)
        .map((s) =>
          tag('circle', {
            cx: s.x,
            cy: s.y,
            r: s.r,
            fill: s.fill,
            opacity: s.op,
          }),
        )
        .join(''),
    );

  const sampleKeplerianArc = (
    rx: number,
    a0: number,
    a1: number,
    steps: number,
    yOff: number,
    waveAmp: number,
    waveFreq: number,
    phase: number,
  ): Point[] => {
    const pts: Point[] = [];
    const ry = rx * DISK_INCLINATION;
    for (let i = 0; i <= steps; i++) {
      const t = i / steps;
      const a = a0 + (a1 - a0) * t;
      const w = Math.sin(a * waveFreq + phase + diskSwirlPhase) * waveAmp;
      pts.push([
        SYS_CX + Math.cos(a) * (rx + w * 1.25),
        SYS_CY + yOff + Math.sin(a) * (ry + w * 0.35),
      ]);
    }
    return pts;
  };

  const renderNarrowJet = (
    groupId: string,
    isUpper: boolean,
    filamentCount: number,
  ): string => {
    const yStart = isUpper ? 448 : 716;
    const origEnd = isUpper ? -250 : 1450;
    const yEnd = isUpper ? -450 : 1650;
    const origLen = Math.abs(origEnd - yStart);
    const totalLen = Math.abs(yEnd - yStart);
    const lenRatio = totalLen / origLen;
    const dir = isUpper ? -1 : 1;
    const jetGrad = isUpper ? 'url(#jetUpperGrad)' : 'url(#jetLowerGrad)';

    const sheathBase =
      (isUpper ? 10.5 : 9.0) * clamp(jetSpreadScale, 0.8, 1.05);
    const sheathOrigTip = Math.min(32, (isUpper ? 28 : 24) * jetSpreadScale);
    const sheathTip = sheathBase + (sheathOrigTip - sheathBase) * lenRatio;
    const coreBase = (isUpper ? 4.2 : 3.4) * clamp(jetWidthScale, 0.76, 1.2);
    const coreOrigTip = Math.min(13, (isUpper ? 11.0 : 9.0) * jetWidthScale);
    const coreTip = coreBase + (coreOrigTip - coreBase) * lenRatio;

    let inner = '';

    // 1. Wide luminous under-glow sheath polygon
    inner += tag('path', {
      d:
        `M ${(BH_CX - sheathBase).toFixed(1)} ${yStart} ` +
        `L ${(BH_CX - sheathTip).toFixed(1)} ${yEnd} ` +
        `L ${(BH_CX + sheathTip).toFixed(1)} ${yEnd} ` +
        `L ${(BH_CX + sheathBase).toFixed(1)} ${yStart} Z`,
      fill: jetGrad,
      opacity: clamp((isUpper ? 0.36 : 0.28) * jetOpScale, 0.18, 0.48).toFixed(
        2,
      ),
    });

    // 2. Blazing core beam polygon
    inner += tag('path', {
      d:
        `M ${(BH_CX - coreBase).toFixed(1)} ${yStart} ` +
        `L ${(BH_CX - coreTip).toFixed(1)} ${yEnd} ` +
        `L ${(BH_CX + coreTip).toFixed(1)} ${yEnd} ` +
        `L ${(BH_CX + coreBase).toFixed(1)} ${yStart} Z`,
      fill: jetGrad,
      opacity: clamp((isUpper ? 0.86 : 0.7) * jetOpScale, 0.48, 0.96).toFixed(
        2,
      ),
    });

    // 3. Sharp tapered diamond ignition flare polygon at polar base
    const spikeH = isUpper ? 54 : 42;
    const spikeW = (isUpper ? 7.5 : 6.0) * jetWidthScale;
    const yMid = yStart + dir * (isUpper ? 18 : 14);
    inner += tag('path', {
      d:
        `M ${BH_CX} ${(yStart - dir * 6).toFixed(1)} ` +
        `L ${(BH_CX + spikeW).toFixed(1)} ${yMid.toFixed(1)} ` +
        `L ${BH_CX} ${(yStart + dir * spikeH).toFixed(1)} ` +
        `L ${(BH_CX - spikeW).toFixed(1)} ${yMid.toFixed(1)} Z`,
      fill: palette.jetCore,
      opacity: isUpper ? '0.96' : '0.84',
    });

    const flareX = (isUpper ? 20 : 15) * jetSpreadScale;
    inner += tag('path', {
      d:
        `M ${(BH_CX - flareX).toFixed(1)} ${yMid.toFixed(1)} ` +
        `L ${BH_CX} ${(yMid - 1.4).toFixed(1)} ` +
        `L ${(BH_CX + flareX).toFixed(1)} ${yMid.toFixed(1)} ` +
        `L ${BH_CX} ${(yMid + 1.4).toFixed(1)} Z`,
      fill: palette.jetCyan,
      opacity: '0.80',
    });

    // 4. 20–28 tightly braided helical tapered ribbons
    const filamentPalette = [
      palette.jetCyan,
      palette.jetCobalt,
      palette.jetViolet,
      palette.jetCore,
    ];
    for (let i = 0; i < filamentCount; i++) {
      const norm = filamentCount > 1 ? (i / (filamentCount - 1)) * 2 - 1 : 0;
      const baseAmp = (5 + rng() * 6) * clamp(jetSpreadScale, 0.8, 1.0);
      const tipAmp = Math.min(32, (20 + rng() * 12) * jetSpreadScale);
      const phase = i * 0.85 + rng() * Math.PI * 2;
      const freq = (1.45 + rng() * 1.45) * jetTwistScale;
      const steps = 26;
      const pts: Point[] = [];

      for (let s = 0; s <= steps; s++) {
        const t = s / steps;
        const y = yStart + dir * totalLen * t;
        const tSlope = (t * totalLen) / origLen;
        const env = baseAmp + (tipAmp - baseAmp) * Math.pow(tSlope, 1.12);
        const x =
          BH_CX +
          norm * (env * 0.34) +
          Math.sin(tSlope * Math.PI * 2 * freq + phase) * env * 0.66;
        pts.push([x, y]);
      }

      const isHot = i % 4 === 3;
      const wMid =
        (isHot ? 1.2 + rng() * 1.4 : 1.8 + rng() * 2.4) * jetWidthScale;
      const widths = makeNeedleWidths(
        steps + 1,
        wMid,
        0.32,
        0.28,
        0.18,
        phase,
      );
      inner += tag('path', {
        d: makeTaperedRibbon(pts, widths),
        fill: filamentPalette[i % filamentPalette.length],
        opacity: clamp(
          (isHot ? 0.88 : 0.48 + rng() * 0.36) * jetOpScale,
          0.28,
          0.98,
        ).toFixed(2),
      });
    }

    // 5. Thin razor-sharp longitudinal needle striations
    for (let i = 0; i < 16; i++) {
      const t0 = 0.04 + rng() * 0.74;
      const t1 = Math.min(0.99, t0 + 0.08 + rng() * 0.14);
      const xBase = (rng() - 0.5) * 14 * jetSpreadScale;
      const pts: Point[] = [];
      const steps = 6;
      for (let s = 0; s <= steps; s++) {
        const tt = t0 + (t1 - t0) * (s / steps);
        const y = yStart + dir * totalLen * tt;
        const tSlope = (tt * totalLen) / origLen;
        const x = BH_CX + xBase * (0.45 + tSlope * 0.95);
        pts.push([x, y]);
      }
      const widths = makeNeedleWidths(
        steps + 1,
        (0.75 + rng() * 1.25) * jetWidthScale,
        0.28,
        0.28,
        0,
        0,
      );
      inner += tag('path', {
        d: makeTaperedRibbon(pts, widths),
        fill: i % 3 === 0 ? palette.jetCore : palette.jetCyan,
        opacity: clamp((0.68 + rng() * 0.3) * jetOpScale, 0.42, 0.98).toFixed(
          2,
        ),
      });
    }

    return tag(
      'g',
      {
        id: groupId,
        ...(useBlur ? { filter: 'url(#jetLightBlur)' } : {}),
      },
      inner,
    );
  };

  // Einstein gravitational lensing star arcs
  const einsteinG = tag(
    'g',
    {
      id: 'einstein-arcs',
      fill: 'none',
      stroke: '#dceaff',
      'stroke-linecap': 'round',
    },
    FIXED_EINSTEIN_ARCS.map((a) =>
      tag('path', { d: a.d, 'stroke-width': a.sw, opacity: a.op }),
    ).join(''),
  );

  // Soft ambient disk under-glow
  const ambientHalo = tag('ellipse', {
    id: 'ambient-disk-halo',
    cx: SYS_CX,
    cy: DISK_CY,
    rx: (diskOuterRx * 1.12).toFixed(1),
    ry: (diskOuterRx * DISK_INCLINATION * 1.48).toFixed(1),
    fill: 'url(#ambientDiskGlow)',
  });

  // Back accretion disk
  const backCount = Math.round(140 * diskCountScale);
  let backPaths = '';
  for (let i = 0; i < backCount; i++) {
    const frac = Math.pow(rng(), 1.08);
    const rx = 160 + frac * (diskOuterRx + 20 - 160);
    const span = 0.65 + rng() * 2.25;
    const a0 =
      Math.PI - 0.04 + rng() * Math.max(0.18, Math.PI + 0.08 - span);
    const a1 = Math.min(Math.PI * 2.06, a0 + span);
    const pts = sampleKeplerianArc(
      rx,
      a0,
      a1,
      20,
      8,
      (2.2 + frac * 9.5) * diskWaveScale,
      3.2 + (i % 3) * 0.6,
      rng() * 6.28,
    );

    let col: string;
    let wBase: number;
    let op: number;
    if (frac < 0.16) {
      col = palette.innerCream;
      wBase = 3.2 + rng() * 4.8;
      op = 0.72 + rng() * 0.24;
    } else if (frac < 0.34) {
      col = palette.innerGold;
      wBase = 4.2 + rng() * 6.5;
      op = 0.62 + rng() * 0.26;
    } else if (frac < 0.54) {
      col = palette.midOrange;
      wBase = 5.0 + rng() * 7.8;
      op = 0.52 + rng() * 0.26;
    } else if (frac < 0.68) {
      col = palette.midCoral;
      wBase = 5.2 + rng() * 8.2;
      op = 0.46 + rng() * 0.24;
    } else if (frac < 0.8) {
      col = palette.outerMag;
      wBase = 6.5 + rng() * 11.0;
      op = 0.38 + rng() * 0.24;
    } else if (frac < 0.91) {
      col = palette.outerViolet;
      wBase = 8.0 + rng() * 13.5;
      op = 0.34 + rng() * 0.24;
    } else {
      col = palette.outerCobalt;
      wBase = 9.0 + rng() * 15.0;
      op = 0.3 + rng() * 0.24;
    }

    const widths = makeNeedleWidths(
      pts.length,
      wBase * diskWidthScale,
      0.35,
      0.35,
      0.2,
      rng() * 6.28,
    );
    backPaths += tag('path', {
      d: makeTaperedRibbon(pts, widths),
      fill: col,
      opacity: clamp(op, 0.24, 0.96).toFixed(2),
    });
  }
  const diskBackG = tag(
    'g',
    {
      id: 'disk-back-group',
      'clip-path': 'url(#backDiskClip)',
      ...(useBlur ? { filter: 'url(#diskLightBlur)' } : {}),
    },
    backPaths,
  );

  // Lower jet (behind front disk and docs)
  const jetLowerG = renderNarrowJet('jet-lower-group', false, jetLowerCount);

  // Pinched lensing arch
  const samplePinchedArch = (
    halfW: number,
    crownH: number,
    pinch: number,
    steps: number,
    waveAmp: number,
    phase: number,
  ): Point[] => {
    const pts: Point[] = [];
    for (let i = 0; i <= steps; i++) {
      const u = -1 + (2 * i) / steps;
      const bell = Math.exp(-Math.pow(Math.abs(u) / pinch, 2.25));
      const x = BH_CX + u * halfW;
      const y =
        BH_CY +
        14 +
        12 * u * u -
        crownH * bell +
        Math.sin(u * Math.PI * 2.5 + phase) * waveAmp;
      pts.push([x, y]);
    }
    return pts;
  };

  let archPaths = '';
  const upperArchBands = [
    { hw: 448, h: 292, p: 0.6, w: 22, col: palette.outerViolet, op: 0.36 },
    { hw: 422, h: 274, p: 0.62, w: 18, col: palette.outerMag, op: 0.44 },
    { hw: 394, h: 256, p: 0.64, w: 15, col: palette.midCoral, op: 0.56 },
    { hw: 364, h: 238, p: 0.66, w: 12, col: palette.midOrange, op: 0.68 },
    { hw: 334, h: 220, p: 0.68, w: 10, col: palette.innerGold, op: 0.78 },
    { hw: 302, h: 202, p: 0.7, w: 8.2, col: palette.innerGold, op: 0.86 },
    { hw: 268, h: 184, p: 0.72, w: 6.2, col: palette.innerCream, op: 0.92 },
    { hw: 236, h: 166, p: 0.74, w: 4.0, col: '#ffffff', op: 0.95 },
  ];
  for (let i = 0; i < upperArchBands.length; i++) {
    const b = upperArchBands[i];
    const pts = samplePinchedArch(
      b.hw,
      b.h * archHeightMul,
      b.p,
      28,
      (1.2 + (upperArchBands.length - i) * 0.42) * diskWaveScale,
      rng() * 6.28,
    );
    const widths = makeNeedleWidths(
      pts.length,
      b.w * diskWidthScale,
      0.45,
      0.45,
      0.14,
      rng() * 6.28,
    );
    archPaths += tag('path', {
      d: makeTaperedRibbon(pts, widths),
      fill: b.col,
      opacity: b.op.toFixed(2),
    });
  }

  for (let i = 0; i < 14; i++) {
    const frac = i / 13;
    const pts = samplePinchedArch(
      245 + frac * 170,
      (172 + frac * 102) * archHeightMul,
      0.66 + (1 - frac) * 0.08,
      24,
      1.6 * diskWaveScale,
      rng() * 6.28,
    );
    const widths = makeNeedleWidths(
      pts.length,
      (1.8 + rng() * 2.6) * diskWidthScale,
      0.3,
      0.3,
      0.12,
      0,
    );
    archPaths += tag('path', {
      d: makeTaperedRibbon(pts, widths),
      fill:
        frac < 0.35
          ? palette.innerCream
          : frac < 0.7
            ? palette.innerGold
            : palette.midOrange,
      opacity: (0.6 + rng() * 0.32).toFixed(2),
    });
  }

  const lowerArchBands = [
    { r: BH_R + 18, w: 6.5, col: palette.midOrange, op: 0.48 },
    { r: BH_R + 11, w: 3.4, col: palette.innerGold, op: 0.68 },
    { r: BH_R + 5, w: 1.7, col: palette.innerCream, op: 0.84 },
  ];
  for (const la of lowerArchBands) {
    const pts: Point[] = [];
    for (let i = 0; i <= 22; i++) {
      const a = 0.22 + (Math.PI - 0.44) * (i / 22);
      pts.push([
        BH_CX + Math.cos(a) * la.r,
        BH_CY + 5 + Math.sin(a) * (la.r * 0.96),
      ]);
    }
    const widths = makeNeedleWidths(
      pts.length,
      la.w * diskWidthScale,
      0.3,
      0.3,
      0.08,
      0,
    );
    archPaths += tag('path', {
      d: makeTaperedRibbon(pts, widths),
      fill: la.col,
      opacity: la.op.toFixed(2),
    });
  }

  const archG = tag(
    'g',
    {
      id: 'arch-plasma-group',
      ...(useBlur ? { filter: 'url(#diskLightBlur)' } : {}),
    },
    archPaths,
  );

  // Event horizon shadow & sharp unblurred double photon ring
  const horizon = tag('circle', {
    id: 'event-horizon',
    cx: BH_CX,
    cy: BH_CY,
    r: BH_R,
    fill: 'url(#horizonGrad)',
  });

  const photonG = tag(
    'g',
    { id: 'photon-ring', fill: 'none' },
    tag('circle', {
      cx: BH_CX,
      cy: BH_CY,
      r: 136.5,
      stroke: palette.innerGold,
      'stroke-width': '3.0',
      opacity: '0.45',
    }) +
      tag('circle', {
        cx: BH_CX,
        cy: BH_CY,
        r: 135.0,
        stroke: palette.innerGold,
        'stroke-width': '1.8',
        opacity: '0.88',
      }) +
      tag('circle', {
        cx: BH_CX,
        cy: BH_CY,
        r: 134.5,
        stroke: '#ffffff',
        'stroke-width': '1.0',
        opacity: '0.99',
      }),
  );

  // Front accretion disk + spark wisps + dust lanes
  const frontCount = Math.round(240 * diskCountScale);
  let frontPaths = '';
  for (let i = 0; i < frontCount; i++) {
    const frac = Math.pow(rng(), 1.12);
    const rx = 148 + frac * (diskOuterRx - 148);
    const span = 0.52 + rng() * 2.15;
    const a0 = -0.05 + rng() * Math.max(0.18, Math.PI + 0.1 - span);
    const a1 = Math.min(Math.PI + 0.06, a0 + span);
    const midA = 0.5 * (a0 + a1);
    const isLeft = Math.cos(midA) < 0;
    const dopMul = isLeft
      ? 1 + 0.24 * dopplerBoost * Math.abs(Math.cos(midA))
      : 0.9;

    const pts = sampleKeplerianArc(
      rx,
      a0,
      a1,
      22,
      11,
      (1.8 + frac * 10.5) * diskWaveScale,
      3.0 + (i % 4) * 0.55,
      rng() * 6.28,
    );

    let col: string;
    let wBase: number;
    let op: number;
    if (frac < 0.16) {
      col = palette.innerCream;
      wBase = 2.6 + rng() * 4.5;
      op = 0.76 + rng() * 0.22;
    } else if (frac < 0.34) {
      col = palette.innerGold;
      wBase = 3.8 + rng() * 6.2;
      op = 0.66 + rng() * 0.24;
    } else if (frac < 0.52) {
      col = palette.midOrange;
      wBase = 4.6 + rng() * 7.8;
      op = 0.56 + rng() * 0.24;
    } else if (frac < 0.66) {
      col = palette.midCoral;
      wBase = 5.0 + rng() * 8.4;
      op = 0.48 + rng() * 0.24;
    } else if (frac < 0.79) {
      col = palette.outerMag;
      wBase = 6.2 + rng() * 10.5;
      op = 0.42 + rng() * 0.24;
    } else if (frac < 0.9) {
      col = palette.outerViolet;
      wBase = 7.4 + rng() * 12.8;
      op = 0.38 + rng() * 0.24;
    } else {
      col = palette.outerCobalt;
      wBase = 8.4 + rng() * 14.5;
      op = 0.34 + rng() * 0.24;
    }

    const widths = makeNeedleWidths(
      pts.length,
      wBase * diskWidthScale,
      0.32,
      0.32,
      0.22,
      rng() * 6.28,
    );
    frontPaths += tag('path', {
      d: makeTaperedRibbon(pts, widths),
      fill: col,
      opacity: clamp(op * dopMul, 0.26, 0.98).toFixed(2),
    });
  }

  for (let i = 0; i < 20; i++) {
    const rx = 152 + rng() * 195;
    const a0 = 0.1 + rng() * (Math.PI - 0.62);
    const span = 0.26 + rng() * 0.52;
    const pts = sampleKeplerianArc(
      rx,
      a0,
      a0 + span,
      14,
      10,
      1.8 * diskWaveScale,
      3.0,
      rng() * 6.28,
    );
    const widths = makeNeedleWidths(
      pts.length,
      (0.9 + rng() * 1.4) * diskWidthScale,
      0.28,
      0.28,
      0.1,
      0,
    );
    frontPaths += tag('path', {
      d: makeTaperedRibbon(pts, widths),
      fill: '#ffffff',
      opacity: (0.68 + rng() * 0.3).toFixed(2),
    });
  }

  let dustPaths = '';
  const dustCount = 16;
  for (let i = 0; i < dustCount; i++) {
    const frac = i / (dustCount - 1);
    const rx = 285 + frac * (diskOuterRx * 0.58);
    const span = 0.65 + rng() * 1.65;
    const a0 = 0.06 + rng() * Math.max(0.2, Math.PI - span - 0.06);
    const pts = sampleKeplerianArc(
      rx,
      a0,
      a0 + span,
      20,
      12,
      (4.0 + rng() * 6.8) * diskWaveScale,
      3.4,
      dustPhase + i * 0.7,
    );
    const widths = makeNeedleWidths(
      pts.length,
      (4.8 + rng() * 10.5) * dustWidthMul,
      0.35,
      0.35,
      0.26,
      dustPhase + i,
    );
    dustPaths += tag('path', {
      d: makeTaperedRibbon(pts, widths),
      fill: palette.dustDark,
      opacity: (0.5 + rng() * 0.26).toFixed(2),
    });
  }
  frontPaths += tag('g', { id: 'front-dust-lanes' }, dustPaths);

  const diskFrontG = tag(
    'g',
    {
      id: 'disk-front-group',
      'clip-path': 'url(#frontDiskClip)',
      ...(useBlur ? { filter: 'url(#diskLightBlur)' } : {}),
    },
    frontPaths,
  );

  // Upper jet (in front of lensing arch and docs)
  const jetUpperG = renderNarrowJet('jet-upper-group', true, jetUpperCount);

  // Adapted document spiral split behind / in front of the black hole
  const spiral = buildDocumentSpiral();
  const docsBackG = tag(
    'g',
    {
      id: 'docs-back-group',
      opacity: '0.88',
      filter: 'url(#docShade)',
    },
    spiral.backDocs,
  );
  const docsFrontG = tag(
    'g',
    {
      id: 'docs-front-group',
      filter: 'url(#docShade)',
    },
    spiral.frontDocs,
  );

  // Locked +18° tilted system with proper occlusion ordering
  const sys = tag(
    'g',
    {
      id: 'bh-system',
      transform: `rotate(${SYS_TILT_DEG} ${SYS_CX} ${SYS_CY})`,
    },
    einsteinG +
      ambientHalo +
      diskBackG +
      jetLowerG +
      docsBackG +
      archG +
      horizon +
      photonG +
      diskFrontG +
      docsFrontG +
      jetUpperG,
  );

  // Foreground unblurred 4-point diffraction-spike stars
  const fgStars = [
    { x: 1244, y: 952, r: 28, w: 1.4, col: '#ffffff', core: 2.4 },
    { x: 1402, y: 748, r: 22, w: 1.15, col: '#ffe8bf', core: 1.9 },
    { x: 1118, y: 896, r: 14, w: 0.85, col: '#d6ecff', core: 1.4 },
  ];
  const fgStarsG = tag(
    'g',
    { id: 'fg-diffraction-stars' },
    fgStars
      .map((s) =>
        tag(
          'g',
          { transform: `translate(${s.x}, ${s.y})` },
          tag('circle', {
            r: (s.r * 0.48).toFixed(1),
            fill: 'url(#fgStarGlow)',
            opacity: '0.84',
          }) +
            tag('path', {
              d: `M ${-s.r} 0 L 0 ${-s.w} L ${s.r} 0 L 0 ${s.w} Z`,
              fill: s.col,
              opacity: '0.96',
            }) +
            tag('path', {
              d: `M 0 ${-s.r} L ${s.w} 0 L 0 ${s.r} L ${-s.w} 0 Z`,
              fill: s.col,
              opacity: '0.96',
            }) +
            tag('circle', { r: s.core, fill: '#ffffff' }),
        ),
      )
      .join(''),
  );

  const body = `<defs>${defs}</defs>${bg}${sys}${fgStarsG}`;
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${VIEWBOX_WIDTH} ${VIEWBOX_HEIGHT}" preserveAspectRatio="xMidYMid meet">${body}</svg>`;

  return {
    seed: currentSeed,
    blur,
    palette,
    body,
    svg,
    docCounts: {
      back: spiral.back,
      front: spiral.front,
      total: spiral.back + spiral.front,
    },
  };
}
