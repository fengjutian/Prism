import {defineConfig} from "vitest/config";
import {fileURLToPath} from "node:url";

const sharedDir = fileURLToPath(new URL("./src/shared", import.meta.url));
const prismUiEntry = fileURLToPath(new URL("./packages/ui/src/index.ts", import.meta.url));

export default defineConfig({
  // 与 vite.config.ts 保持一致，否则测试里的 @prism/ui / @shared 别名解析不到。
  resolve: {
    alias: [
      {find: "@prism/ui", replacement: prismUiEntry},
      {find: "@shared", replacement: sharedDir},
    ],
  },
  test: {
    // 默认按核数起 worker（22 个），jsdom 会吃满内存导致随机超时；限制到 2 个。
    maxWorkers: 2,
    environment: "jsdom",
    // 组件也走测试：SettingsPage 这类页面只有渲染一次才知道 provider/路由接错没有。
    include: ["src/**/*.test.{js,ts,tsx}", "packages/ui/src/**/*.test.{ts,tsx}"],
    coverage: {
      provider: "v8",
      reporter: ["text", "json-summary"],
      reportsDirectory: "coverage",
    },
    restoreMocks: true,
    clearMocks: true,
  },
});
