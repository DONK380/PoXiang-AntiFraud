import { defineConfig } from "vite";
import vue from "@vitejs/plugin-vue";

// 前端在生产环境由 FastAPI 同源托管（/ 与 /assets），
// 所以 base 用默认的 "/"；开发时用 devServer 代理后端。
export default defineConfig({
  plugins: [vue()],
  build: {
    outDir: "dist",
    emptyOutDir: true,
    chunkSizeWarningLimit: 900
  },
  server: {
    port: 5173,
    proxy: {
      "/health": "http://127.0.0.1:7860",
      "/api": "http://127.0.0.1:7860",
      "/samples": "http://127.0.0.1:7860"
    }
  }
});
