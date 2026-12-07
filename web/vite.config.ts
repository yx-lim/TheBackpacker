import { defineConfig } from "vite";

// In development, /api is proxied to the FastAPI server (make api).
// In production, set VITE_API_URL to the public API address.
export default defineConfig({
  build: { chunkSizeWarningLimit: 1200 }, // maplibre-gl is ~800 kB on its own
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: "http://localhost:8000",
        rewrite: (p) => p.replace(/^\/api/, ""),
      },
    },
  },
});
