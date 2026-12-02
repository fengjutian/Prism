import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), "");
  const proxyTarget = env.VITE_PROXY_TARGET || "http://127.0.0.1:8000";
  return {
    plugins: [react()],
    server: {
      port: 5173,
      // src-tauri/target 是编译产物，监听它会把 dev server 拖死
      watch: { ignored: ["**/src-tauri/**"] },
      // 浏览器构建走同源 /api，由 Vite 代到后端；这样本机任意端口、
      // localhost / 127.0.0.1 都不会再被 CORS 拦截。
      proxy: {
        "/api": { target: proxyTarget, changeOrigin: true },
        "/health": { target: proxyTarget, changeOrigin: true },
      },
    },
    build: {
      chunkSizeWarningLimit: 1300,
      // 基础库 / 路由单独成 vendor chunk：业务代码改动不会让整包缓存失效
      rollupOptions: {
        output: {
          manualChunks(id) {
            if (!id.includes("node_modules")) return;
            if (/node_modules[\\/](react|react-dom|scheduler)[\\/]/.test(id)) return "react";
            if (/node_modules[\\/](react-router|react-router-dom|@remix-run)[\\/]/.test(id)) return "router";
            return;
          },
        },
      },
    },
  };
});
