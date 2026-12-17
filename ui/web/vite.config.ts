import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// npm run dev: the API runs separately (uv run python -m ui) and is proxied
export default defineConfig({
  plugins: [react()],
  server: { proxy: { "/api": "http://127.0.0.1:8765" } },
  build: { outDir: "dist", emptyOutDir: true, chunkSizeWarningLimit: 2000 },
});
