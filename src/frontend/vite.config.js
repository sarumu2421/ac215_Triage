import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// the browser calls /api/... on the frontend's own origin and vite forwards it to the
// api service (same origin -> no CORS setup needed in the api). in docker, compose sets
// API_URL=http://api:8000; running locally (npm run dev) it defaults to localhost:8000
const API_URL = process.env.API_URL || "http://localhost:8000";

export default defineConfig({
  plugins: [react()],
  server: {
    host: true, // listen on 0.0.0.0 so the port is reachable from outside the container
    port: 3000,
    proxy: {
      // changeOrigin: send the api's own host header - cloud run routes by host, so
      // without it a request to https://<api>.run.app gets a 404
      "/api": { target: API_URL, changeOrigin: true, rewrite: (path) => path.replace(/^\/api/, "") },
    },
  },
});
