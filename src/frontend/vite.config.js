import { fileURLToPath } from "node:url";

import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// synthetic patients belong to src/patients - read them in place instead of copying.
// in docker, compose mounts src/patients at /patients, which is ../patients from /app,
// so the same relative path works both locally and in the container
const PATIENTS_DIR = fileURLToPath(new URL("../patients", import.meta.url));

export default defineConfig({
  plugins: [react()],
  resolve: { alias: { "@patients": PATIENTS_DIR } },
  server: {
    host: true, // listen on 0.0.0.0 so the port is reachable from outside the container
    port: 3000,
    fs: { allow: [".", PATIENTS_DIR] }, // vite blocks files outside the project root by default
    // browser calls /api/... on this server, which forwards them to the api (strips /api).
    // same origin for the browser, so the api needs no CORS setup. API_URL is set by
    // docker compose (http://api:8000); running vite outside docker -> localhost:8000
    proxy: {
      "/api": {
        target: process.env.API_URL || "http://localhost:8000",
        rewrite: (path) => path.replace(/^\/api/, ""),
      },
    },
  },
});
