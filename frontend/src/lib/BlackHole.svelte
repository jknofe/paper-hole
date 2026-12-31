<script lang="ts">
  import {
    DEFAULT_BLUR,
    DISK_BLUR_IDS,
    generateBlackHole,
    JET_BLUR_IDS,
    VIEWBOX_HEIGHT,
    VIEWBOX_WIDTH,
  } from './black-hole';

  let { seed, blur = DEFAULT_BLUR }: { seed: number; blur?: number } = $props();

  let svgEl: SVGSVGElement | undefined = $state();
  let repaintTick = 0;

  const scene = $derived(generateBlackHole(seed, { blur }));

  // Keep Safari/WebKit Gaussian blur repainted cleanly after every reseed.
  $effect(() => {
    const active = scene;
    const svg = svgEl;
    if (!svg) return;

    const diskBlurNode = svg.querySelector('#diskBlurNode') as SVGFEGaussianBlurElement | null;
    const jetBlurNode = svg.querySelector('#jetBlurNode') as SVGFEGaussianBlurElement | null;

    if (active.blur <= 0.01) {
      if (diskBlurNode) {
        if (typeof diskBlurNode.setStdDeviation === 'function') diskBlurNode.setStdDeviation(0, 0);
        diskBlurNode.setAttribute('stdDeviation', '0');
      }
      if (jetBlurNode) {
        if (typeof jetBlurNode.setStdDeviation === 'function') jetBlurNode.setStdDeviation(0, 0);
        jetBlurNode.setAttribute('stdDeviation', '0');
      }
      for (const id of [...DISK_BLUR_IDS, ...JET_BLUR_IDS]) {
        const g = svg.querySelector(`#${id}`) as SVGGElement | null;
        if (g) {
          g.removeAttribute('filter');
          g.style.filter = '';
        }
      }
      return;
    }

    const strVal = active.blur.toFixed(1);
    if (diskBlurNode) {
      if (typeof diskBlurNode.setStdDeviation === 'function') {
        diskBlurNode.setStdDeviation(active.blur, active.blur);
      }
      diskBlurNode.setAttribute('stdDeviation', strVal);
    }
    if (jetBlurNode) {
      if (typeof jetBlurNode.setStdDeviation === 'function') {
        jetBlurNode.setStdDeviation(active.blur, active.blur);
      }
      jetBlurNode.setAttribute('stdDeviation', strVal);
    }

    repaintTick = (repaintTick + 1) & 1;
    const microOp = repaintTick ? '0.9999' : '1';

    for (const id of DISK_BLUR_IDS) {
      const g = svg.querySelector(`#${id}`) as SVGGElement | null;
      if (g) {
        g.setAttribute('filter', 'url(#diskLightBlur)');
        g.style.filter = '';
        g.setAttribute('opacity', microOp);
      }
    }
    for (const id of JET_BLUR_IDS) {
      const g = svg.querySelector(`#${id}`) as SVGGElement | null;
      if (g) {
        g.setAttribute('filter', 'url(#jetLightBlur)');
        g.style.filter = '';
        g.setAttribute('opacity', microOp);
      }
    }
  });
</script>

<div class="space-bg" aria-hidden="true">
  <svg
    bind:this={svgEl}
    class="space-svg"
    xmlns="http://www.w3.org/2000/svg"
    viewBox="0 0 {VIEWBOX_WIDTH} {VIEWBOX_HEIGHT}"
    preserveAspectRatio="xMidYMid meet"
  >
    {@html scene.body}
  </svg>
</div>
