import { svelte } from '@sveltejs/vite-plugin-svelte';
import { defineConfig } from 'vite';

export default defineConfig({
  plugins: [svelte()],
  build: {
    chunkSizeWarningLimit: 1500,
    // These know light-dark(). For older ones the build replaces it by something
    // that ignores a color-scheme set on a part of the page.
    cssTarget: ['chrome123', 'safari17.5', 'firefox120'],
  },
  server: { proxy: { '/api': 'http://127.0.0.1:8080' } },
});
