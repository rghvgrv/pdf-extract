import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// npm run dev: the API runs separately (uv run python -m ui) and is proxied
export default defineConfig({
  plugins: [react()],
  // changeOrigin off: the API compares Origin with Host, both must be the dev server's
  server: { proxy: { "/api": { target: "http://127.0.0.1:8765", changeOrigin: false } } },
  build: { outDir: "dist", emptyOutDir: true, chunkSizeWarningLimit: 2000 },
});
