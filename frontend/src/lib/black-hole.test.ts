import { describe, expect, it } from 'vitest';
import {
  BH_CX,
  BH_CY,
  BH_R,
  DEFAULT_BLUR,
  DISK_BLUR_IDS,
  DISK_CY,
  DISK_INCLINATION,
  EVENT_HORIZON_ID,
  generateBlackHole,
  isEventHorizonTarget,
  JET_BLUR_IDS,
  nextSeed,
  projectDiskPoint,
  SYS_CX,
  SYS_CY,
  SYS_TILT_DEG,
} from './black-hole';

describe('black hole generator', () => {
  it('is deterministic for identical seeds including base seed 0', () => {
    const baseA = generateBlackHole(0);
    const baseB = generateBlackHole(0);
    expect(baseA.svg).toBe(baseB.svg);
    expect(baseA.palette).toEqual(baseB.palette);

    const seededA = generateBlackHole(42);
    const seededB = generateBlackHole(42);
    expect(seededA.svg).toBe(seededB.svg);
    expect(seededA.palette).toEqual(seededB.palette);
  });

  it('varies palette and geometry across seeds while locking +18° tilt', () => {
    const a = generateBlackHole(101);
    const b = generateBlackHole(2026);
    expect(a.palette).not.toEqual(b.palette);
    expect(a.body).not.toBe(b.body);

    const expectedTilt = `transform="rotate(${SYS_TILT_DEG} ${SYS_CX} ${SYS_CY})"`;
    expect(a.body).toContain(expectedTilt);
    expect(b.body).toContain(expectedTilt);
  });

  it('emits cross-browser single-pass feGaussianBlur filters with no feMerge or mix-blend-mode', () => {
    const scene = generateBlackHole(7);
    expect(DEFAULT_BLUR).toBe(4);
    expect(scene.blur).toBe(DEFAULT_BLUR);
    expect(scene.body).toContain('id="diskLightBlur"');
    expect(scene.body).toContain('id="jetLightBlur"');
    expect(scene.body).toContain('filterUnits="userSpaceOnUse"');
    expect(scene.body).toContain('stdDeviation="4.0"');
    expect(scene.body).not.toContain('<feMerge');
    expect(scene.body).not.toContain('mix-blend-mode');

    for (const id of DISK_BLUR_IDS) {
      expect(scene.body).toMatch(
        new RegExp(`id="${id}"[^>]*filter="url\\(#diskLightBlur\\)"`),
      );
    }
    for (const id of JET_BLUR_IDS) {
      expect(scene.body).toMatch(
        new RegExp(`id="${id}"[^>]*filter="url\\(#jetLightBlur\\)"`),
      );
    }

    const diskFilter = scene.body.match(
      /<filter id="diskLightBlur"[^>]*>([\s\S]*?)<\/filter>/,
    );
    const jetFilter = scene.body.match(
      /<filter id="jetLightBlur"[^>]*>([\s\S]*?)<\/filter>/,
    );
    expect(diskFilter?.[1].match(/<feGaussianBlur/g)?.length).toBe(1);
    expect(jetFilter?.[1].match(/<feGaussianBlur/g)?.length).toBe(1);
  });

  it('removes group filter attributes when blur is zero', () => {
    const sharp = generateBlackHole(7, { blur: 0 });
    expect(sharp.blur).toBe(0);
    expect(sharp.body).toContain('id="diskBlurNode" in="SourceGraphic" stdDeviation="0"');
    expect(sharp.body).toContain('id="jetBlurNode" in="SourceGraphic" stdDeviation="0"');
    expect(sharp.body).not.toContain('filter="url(#diskLightBlur)"');
    expect(sharp.body).not.toContain('filter="url(#jetLightBlur)"');
  });

  it('projects disk points using BH_R, DISK_INCLINATION and perspective', () => {
    const [rx, ry] = projectDiskPoint([1, 0]);
    expect(rx).toBeCloseTo(SYS_CX + BH_R, 5);
    expect(ry).toBeCloseTo(DISK_CY, 5);

    const [, yFront] = projectDiskPoint([0, 1]);
    const [, yBack] = projectDiskPoint([0, -1]);
    const dyFront = yFront - DISK_CY;
    const dyBack = DISK_CY - yBack;
    expect(dyFront).toBeGreaterThan(BH_R * DISK_INCLINATION);
    expect(dyBack).toBeLessThan(BH_R * DISK_INCLINATION);
    expect(dyFront).toBeGreaterThan(dyBack);
  });

  it('layers back and front document spirals around the event horizon without NaN/Infinity', () => {
    const scene = generateBlackHole(11);
    expect(scene.docCounts.back).toBeGreaterThan(0);
    expect(scene.docCounts.front).toBeGreaterThan(0);
    expect(scene.docCounts.total).toBe(
      scene.docCounts.back + scene.docCounts.front,
    );

    const docsBackPos = scene.body.indexOf('id="docs-back-group"');
    const horizonPos = scene.body.indexOf('id="event-horizon"');
    const diskFrontPos = scene.body.indexOf('id="disk-front-group"');
    const docsFrontPos = scene.body.indexOf('id="docs-front-group"');
    const jetUpperPos = scene.body.indexOf('id="jet-upper-group"');

    expect(docsBackPos).toBeGreaterThan(-1);
    expect(docsBackPos).toBeLessThan(horizonPos);
    expect(diskFrontPos).toBeGreaterThan(horizonPos);
    expect(docsFrontPos).toBeGreaterThan(diskFrontPos);
    expect(docsFrontPos).toBeLessThan(jetUpperPos);

    expect(scene.body).toContain('mask="url(#fall)"');
    expect(scene.body).not.toContain('NaN');
    expect(scene.body).not.toContain('Infinity');
  });

  it('emits the clickable event horizon circle inside the tilted system', () => {
    const scene = generateBlackHole(11);
    const sysPos = scene.body.indexOf('id="bh-system"');
    const horizonMatch = scene.body.match(
      new RegExp(`<circle id="${EVENT_HORIZON_ID}"[^>]*fill="url\\(#horizonGrad\\)"[^>]*/>`),
    );
    expect(horizonMatch).not.toBeNull();
    expect(scene.body.indexOf(horizonMatch![0])).toBeGreaterThan(sysPos);
  });

  it('fades the plunging document only at its left-limb tip without bisecting the body', () => {
    const scene = generateBlackHole(11);
    const match = scene.body.match(
      /<g mask="url\(#fall\)"><path fill="url\(#paper\)" d="([^"]+)"/,
    );
    expect(match).not.toBeNull();
    const coords = [...match![1].matchAll(/(-?\d+(?:\.\d+)?) (-?\d+(?:\.\d+)?)/g)].map(
      ([, x, y]) => [Number(x), Number(y)] as const,
    );
    expect(coords.length).toBeGreaterThan(20);

    const fallRadius = BH_R * 1.07;
    const masked = coords.filter(
      ([x, y]) => Math.hypot(x - BH_CX, y - BH_CY) < fallRadius + 16,
    );
    const outside = coords.filter(
      ([x, y]) => Math.hypot(x - BH_CX, y - BH_CY) >= fallRadius + 16,
    );

    expect(masked.length).toBeGreaterThan(0);
    expect(outside.length).toBeGreaterThan(0);
    // Every point inside the fade zone sits on the left limb rather than crossing
    // in front of the shadow center where the circular mask would erase the middle.
    for (const [x] of masked) {
      expect(x).toBeLessThan(BH_CX - BH_R * 0.5);
    }
    // Verify the outline enters the fade zone once (at its tip) and does not exit
    // and re-enter on the opposite side of the shadow.
    const distances = coords.map(([x, y]) => Math.hypot(x - BH_CX, y - BH_CY));
    let transitions = 0;
    for (let i = 1; i < distances.length; i++) {
      if (distances[i - 1] < fallRadius !== distances[i] < fallRadius) {
        transitions += 1;
      }
    }
    expect(transitions).toBe(2);
  });
});

describe('reseeding helpers', () => {
  it('always returns a non-zero seed different from previous', () => {
    const constantRng = () => 0.5;
    const first = nextSeed(0, constantRng);
    expect(first).toBeGreaterThan(0);
    expect(first).toBeLessThanOrEqual(0xfffffe);

    const second = nextSeed(first, constantRng);
    expect(second).toBeGreaterThan(0);
    expect(second).toBeLessThanOrEqual(0xfffffe);
    expect(second).not.toBe(first);

    expect(nextSeed(0xfffffe, () => 1)).not.toBe(0xfffffe);
    expect(nextSeed(0, () => 0)).toBe(1);
  });

  it('triggers reseed only for the event horizon element target', () => {
    expect(isEventHorizonTarget({ id: EVENT_HORIZON_ID } as unknown as EventTarget)).toBe(true);
    expect(isEventHorizonTarget({ id: 'photon-ring' } as unknown as EventTarget)).toBe(false);
    expect(isEventHorizonTarget({ id: '' } as unknown as EventTarget)).toBe(false);
    expect(isEventHorizonTarget({} as EventTarget)).toBe(false);
    expect(isEventHorizonTarget(null)).toBe(false);
  });
});
