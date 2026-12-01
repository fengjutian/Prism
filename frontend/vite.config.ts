import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: { port: 5173 },
  build: {
    chunkSizeWarningLimit: 1200,
    // 组件库/路由单独成 vendor chunk：业务代码改动不会让整包缓存失效
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (!id.includes("node_modules")) return;
          if (/node_modules[\\/](react|react-dom|scheduler)[\\/]/.test(id)) return "react";
          if (/node_modules[\\/](antd|@ant-design|rc-[^\\/]+)[\\/]/.test(id)) return "antd";
          if (/node_modules[\\/](react-router|react-router-dom|@remix-run)[\\/]/.test(id)) return "router";
          return;
        },
      },
    },
  },
});
