import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  root: __dirname,
  plugins: [react()],
  base: "/",
  build: {
    outDir: "../web/dist",
    emptyOutDir: true,
  },
  server: {
    port: 5173,
    proxy: {
      "/api": "http://127.0.0.1:8787",
      // 开发时沿用旧静态目录里的素材（如需）
      "/web": {
        target: "http://127.0.0.1:8787",
        changeOrigin: true,
      },
    },
  },
});
