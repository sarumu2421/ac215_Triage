import { fileURLToPath } from "node:url";

import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// synthetic patients belong to src/synthea - read them in place instead of copying.
// in docker, compose mounts src/synthea at /synthea, which is ../synthea from /app,
// so the same relative path works both locally and in the container
const SYNTHEA_DIR = fileURLToPath(new URL("../synthea", import.meta.url));

export default defineConfig({
  plugins: [react()],
  resolve: { alias: { "@synthea": SYNTHEA_DIR } },
  server: {
    host: true, // listen on 0.0.0.0 so the port is reachable from outside the container
    port: 3000,
    fs: { allow: [".", SYNTHEA_DIR] }, // vite blocks files outside the project root by default
  },
});
