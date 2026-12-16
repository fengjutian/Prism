import {MonacoEditor as Editor} from "@prism/ui";
import "@shared/editor/monaco";
import "monaco-editor/esm/vs/editor/contrib/find/browser/findController.js";
import {useEffect, useState} from "react";
import {usePreferences} from "../../../preferences/Preferences";

const languageLoaders = new Map<string, () => Promise<unknown>>([
  ["typescript", () => import("monaco-editor/esm/vs/basic-languages/typescript/typescript.contribution.js")],
  ["javascript", () => import("monaco-editor/esm/vs/basic-languages/javascript/javascript.contribution.js")],
  ["markdown", () => import("monaco-editor/esm/vs/basic-languages/markdown/markdown.contribution.js")],
  ["css", () => import("monaco-editor/esm/vs/basic-languages/css/css.contribution.js")],
  ["scss", () => import("monaco-editor/esm/vs/basic-languages/scss/scss.contribution.js")],
  ["less", () => import("monaco-editor/esm/vs/basic-languages/less/less.contribution.js")],
  ["html", () => import("monaco-editor/esm/vs/basic-languages/html/html.contribution.js")],
  ["xml", () => import("monaco-editor/esm/vs/basic-languages/xml/xml.contribution.js")],
  ["yaml", () => import("monaco-editor/esm/vs/basic-languages/yaml/yaml.contribution.js")],
  ["ini", () => import("monaco-editor/esm/vs/basic-languages/ini/ini.contribution.js")],
  ["shell", () => import("monaco-editor/esm/vs/basic-languages/shell/shell.contribution.js")],
  ["powershell", () => import("monaco-editor/esm/vs/basic-languages/powershell/powershell.contribution.js")],
  ["bat", () => import("monaco-editor/esm/vs/basic-languages/bat/bat.contribution.js")],
  ["python", () => import("monaco-editor/esm/vs/basic-languages/python/python.contribution.js")],
  ["go", () => import("monaco-editor/esm/vs/basic-languages/go/go.contribution.js")],
  ["rust", () => import("monaco-editor/esm/vs/basic-languages/rust/rust.contribution.js")],
  ["java", () => import("monaco-editor/esm/vs/basic-languages/java/java.contribution.js")],
  ["kotlin", () => import("monaco-editor/esm/vs/basic-languages/kotlin/kotlin.contribution.js")],
  ["scala", () => import("monaco-editor/esm/vs/basic-languages/scala/scala.contribution.js")],
  ["cpp", () => import("monaco-editor/esm/vs/basic-languages/cpp/cpp.contribution.js")],
  ["csharp", () => import("monaco-editor/esm/vs/basic-languages/csharp/csharp.contribution.js")],
  ["php", () => import("monaco-editor/esm/vs/basic-languages/php/php.contribution.js")],
  ["ruby", () => import("monaco-editor/esm/vs/basic-languages/ruby/ruby.contribution.js")],
  ["swift", () => import("monaco-editor/esm/vs/basic-languages/swift/swift.contribution.js")],
  ["sql", () => import("monaco-editor/esm/vs/basic-languages/sql/sql.contribution.js")],
  ["lua", () => import("monaco-editor/esm/vs/basic-languages/lua/lua.contribution.js")],
  ["perl", () => import("monaco-editor/esm/vs/basic-languages/perl/perl.contribution.js")],
  ["r", () => import("monaco-editor/esm/vs/basic-languages/r/r.contribution.js")],
  ["dart", () => import("monaco-editor/esm/vs/basic-languages/dart/dart.contribution.js")],
  ["graphql", () => import("monaco-editor/esm/vs/basic-languages/graphql/graphql.contribution.js")],
  ["protobuf", () => import("monaco-editor/esm/vs/basic-languages/protobuf/protobuf.contribution.js")],
  ["hcl", () => import("monaco-editor/esm/vs/basic-languages/hcl/hcl.contribution.js")],
  ["dockerfile", () => import("monaco-editor/esm/vs/basic-languages/dockerfile/dockerfile.contribution.js")],
  ["json", () => import("monaco-editor/esm/vs/language/json/monaco.contribution.js")],
  ["c", () => import("monaco-editor/esm/vs/basic-languages/cpp/cpp.contribution.js")],
]);

/**
 * 只读文件查看器：Monaco + 语法高亮。
 *
 * 没有编辑能力：工作目录对界面是只读的，所以这里关掉 minimap/折叠提示噪音，
 * 只保留搜索、选中和折叠这些查看文件真正用得上的能力。
 */
export default function WorkspaceFileEditor({
  value,
  language,
  wordWrap,
}: {
  value: string;
  language: string;
  wordWrap: boolean;
}) {
  const {isDark, t} = usePreferences();
  const [loadedLanguage, setLoadedLanguage] = useState<string>();
  useEffect(() => {
    const load = languageLoaders.get(language);
    if (!load) return;
    let current = true;
    void load().then(
      () => {
        if (current) setLoadedLanguage(language);
      },
      () => {
        // A failed language chunk leaves the file readable as plain text.
      },
    );
    return () => {
      current = false;
    };
  }, [language]);
  return (
    <div className="ws-monaco">
      <Editor
        height="100%"
        language={loadedLanguage === language ? language : "plaintext"}
        value={value}
        theme={isDark ? "vs-dark" : "vs"}
        options={{
          ariaLabel: t("文件内容（只读）"),
          readOnly: true,
          domReadOnly: true,
          automaticLayout: true,
          minimap: {enabled: false},
          fontFamily: "ui-monospace, SFMono-Regular, Menlo, Consolas, monospace",
          fontSize: 12.5,
          lineHeight: 19,
          lineNumbersMinChars: 3,
          folding: true,
          glyphMargin: false,
          renderLineHighlight: "line",
          renderWhitespace: "selection",
          scrollBeyondLastLine: false,
          smoothScrolling: true,
          mouseWheelZoom: true,
          wordWrap: wordWrap ? "on" : "off",
          wrappingIndent: "same",
          scrollbar: {alwaysConsumeMouseWheel: false, verticalScrollbarSize: 10, horizontalScrollbarSize: 10},
          padding: {top: 10, bottom: 12},
          stickyScroll: {enabled: false},
          overviewRulerLanes: 0,
          hideCursorInOverviewRuler: true,
          guides: {indentation: false, bracketPairs: false},
          bracketPairColorization: {enabled: true},
          contextmenu: true,
          quickSuggestions: false,
          suggestOnTriggerCharacters: false,
          parameterHints: {enabled: false},
          fixedOverflowWidgets: true,
        }}
      />
    </div>
  );
}
