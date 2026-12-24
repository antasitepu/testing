import { defineConfig } from "vite";
import tailwindcss from "@tailwindcss/vite";

const apiPort = Number(process.env.E2E_FIXTURE_PORT ?? "3000");
const apiOrigin = `http://127.0.0.1:${apiPort}`;

export default defineConfig({
  plugins: [tailwindcss()],
  server: {
    host: "127.0.0.1",
    port: 5173,
    proxy: {
      "/api": apiOrigin
    }
  },
  build: {
    outDir: "dist",
    emptyOutDir: true
  }
});
