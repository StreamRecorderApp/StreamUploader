import { defineConfig } from "vite";
import { sveltekit } from "@sveltejs/kit/vite";
// @ts-expect-error type error without @types/node package
import process from "node:process";
const host = process.env.TAURI_DEV_HOST;

// https://vite.dev/config/
export default defineConfig(() => ({
  plugins: [sveltekit()],

  // Opciones pensadas para el desarrollo con Tauri:
  // 1. que Vite no tape los errores de Rust
  clearScreen: false,
  // 2. Tauri espera un puerto fijo: si está ocupado, falla en vez de cambiarlo
  server: {
    port: 1420,
    strictPort: true,
    host: host || "127.0.0.1",
    hmr: host
      ? {
          protocol: "ws",
          host,
          port: 1421,
        }
      : undefined,
    watch: {
      // 3. no vigilar src-tauri desde Vite
      ignored: ["**/src-tauri/**"],
    },
  },
}));
