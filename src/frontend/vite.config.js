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
  // unit + component tests (npm test = vitest run --coverage). jsdom = a fake browser DOM in node,
  // so react components render without a real browser. the real-browser test is tests/e2e (playwright)
  test: {
    environment: "jsdom",
    // component tests type into the form key by key; on a slow or busy machine (docker build in ci) that
    // can pass vitest's default 5 s per test, so allow 15 s
    testTimeout: 15000,
    setupFiles: ["./src/tests/setup.js"],
    coverage: {
      provider: "v8",
      include: ["src/**/*.{js,jsx}"],
      // main.jsx only mounts <App /> into index.html; tests/ is the tests themselves
      exclude: ["src/main.jsx", "src/tests/**"],
      reporter: ["text"],
      // under this % -> npm test fails -> the docker build fails. the dockerfile's COV_FAIL_UNDER
      // build arg overrides it (same as the python services; ci.yml passes min_cov)
      thresholds: Object.fromEntries(["lines", "statements", "functions", "branches"]
        .map((k) => [k, Number(process.env.COV_FAIL_UNDER ?? 85)])),
    },
  },
});
