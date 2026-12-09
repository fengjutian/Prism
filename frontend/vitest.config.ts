import {defineConfig} from "vitest/config";
import {fileURLToPath} from "node:url";

const uiDir = fileURLToPath(new URL("./packages/ui/src", import.meta.url));
const sharedDir = fileURLToPath(new URL("./src/shared", import.meta.url));

export default defineConfig({
  // 与 vite.config.ts 保持一致，否则测试里的 @ui / @shared 别名解析不到。
  resolve: {
    alias: [
      {find: "@ui", replacement: uiDir},
      {find: "@shared", replacement: sharedDir},
    ],
  },
  test: {
    // 22 核默认会起 22 个 jsdom worker，互相拖慢导致随机超时；限制到 4 个。
    maxWorkers: 4,
    environment: "jsdom",
    // 组件也走测试：SettingsPage 这类页面只有渲染一次才知道 provider/路由接错没有。
    include: ["src/**/*.test.{ts,tsx}", "packages/ui/src/**/*.test.{ts,tsx}"],
    restoreMocks: true,
    clearMocks: true,
  },
});
