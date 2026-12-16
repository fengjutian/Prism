import {defineConfig} from "vite";
import {fileURLToPath} from "node:url";
import {resolve} from "node:path";

const here = fileURLToPath(new URL(".", import.meta.url));

/**
 * 只在 UI 包构建时使用；应用内开发由 `@prism/ui` 指向源码入口。
 * 产物：dist/index.js（ESM）+ dist/style.css + dist/types/*.d.ts
 */
export default defineConfig({
  root: here,
  build: {
    lib: {
      entry: resolve(here, "src/index.ts"),
      formats: ["es"],
      fileName: () => "index.js",
    },
    outDir: "dist",
    emptyOutDir: true,
    cssCodeSplit: false,
    rollupOptions: {
      // 宿主提供 react；其余运行时依赖由本包 package.json 声明，不打进 bundle。
      external: (id) =>
        /^(react|react-dom|react\/jsx-runtime|@base-ui\/react|@tanstack\/react-(table|virtual)|lucide-react|@dicebear\/|@chatscope\/|@xyflow\/react|@monaco-editor\/react)/.test(
          id,
        ),
    },
  },
});
