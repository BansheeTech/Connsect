import { fileURLToPath, URL } from "node:url";
import { defineConfig } from "vite";
import vue from "@vitejs/plugin-vue";

const hub = process.env.CONNSECT_URL ?? "http://127.0.0.1:8765";

export default defineConfig({
  plugins: [vue()],
  build: {
    outDir: fileURLToPath(new URL("../src/connsect/web", import.meta.url)),
    emptyOutDir: true,
    // The topic room carries Three.js (about 560 kB) in a chunk of its own, loaded only when a room
    // opens; the main bundle stays as it was.
    chunkSizeWarningLimit: 640,
  },
  server: {
    proxy: {
      "/api": hub,
      "/health": hub,
      "/mcp": hub,
    },
  },
});
