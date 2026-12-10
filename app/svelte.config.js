// Tauri no tiene servidor Node para hacer SSR:
// adapter-static con fallback a index.html deja la web en modo SPA.
// Ver: https://svelte.dev/docs/kit/single-page-apps y https://v2.tauri.app/start/frontend/sveltekit/
import adapter from "@sveltejs/adapter-static";
import { vitePreprocess } from "@sveltejs/vite-plugin-svelte";

/** @type {import('@sveltejs/kit').Config} */
const config = {
  preprocess: vitePreprocess(),
  kit: {
    adapter: adapter({
      fallback: "index.html",
    }),
  },
};

export default config;
