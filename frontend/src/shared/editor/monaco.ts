/**
 * Monaco 编辑器引导（worker + loader 配置）。
 *
 * 这是**编辑器基础设施**，不属于 UI 设计系统；放在 `shared/editor/` 下，
 * 由使用编辑器的页面以 `import "@shared/editor/monaco"` 触发副作用。
 */
import {MonacoLoader as loader} from "@prism/ui";
import * as monaco from "monaco-editor/esm/vs/editor/editor.api.js";
import EditorWorker from "monaco-editor/esm/vs/editor/editor.worker.js?worker";

self.MonacoEnvironment = {
  getWorker: async (_id, label) => {
    if (label === "json") {
      const {default: JsonWorker} = await import("monaco-editor/esm/vs/language/json/json.worker.js?worker");
      return new JsonWorker();
    }
    return new EditorWorker();
  },
};
loader.config({monaco});
