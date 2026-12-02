import {defineConfig} from "vite";
export default defineConfig({
  build: {
    lib: {entry: ".tmp-probe/sizecheck/entry.ts", formats: ["es"], fileName: "out"},
    minify: true,
  },
  logLevel: "error",
});
