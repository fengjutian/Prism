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
      // 真门槛，不是只出一份报告。
      // 2026-12-29 实测：statements 59.34% / branches 56.41% / functions 49.71% / lines 61.33%。
      // 门槛按「比实测低约 2 个点」设——比实测低是为了留出正常改动的余量（少写几行代码
      // 不该让 CI 红），但比「删掉一批测试」或「新增一大片不带测试的代码」要高。
      // 后端覆盖率用的是同样的思路（85% 门槛 vs 实测 87.7%）。
      thresholds: {
        statements: 57,
        branches: 54,
        functions: 47,
        lines: 59,
      },
    },
    restoreMocks: true,
    clearMocks: true,
  },
});
