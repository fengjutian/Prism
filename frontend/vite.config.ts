import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: { port: 5173 },
  build: {
    // antd vendor chunk 现在带上 Table/Descriptions/Collapse（插件结果渲染宿主），
    // 约 1.2 MB。阈值跟着实际体量抬，别让警告变成噪音。
    chunkSizeWarningLimit: 1300,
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
