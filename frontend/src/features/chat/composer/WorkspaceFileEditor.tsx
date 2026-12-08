import Editor from "@monaco-editor/react";
import "../../../shared/ui/monaco";
import "monaco-editor/esm/vs/basic-languages/typescript/typescript.contribution.js";
import "monaco-editor/esm/vs/basic-languages/javascript/javascript.contribution.js";
import "monaco-editor/esm/vs/basic-languages/markdown/markdown.contribution.js";
import "monaco-editor/esm/vs/basic-languages/css/css.contribution.js";
import "monaco-editor/esm/vs/basic-languages/scss/scss.contribution.js";
import "monaco-editor/esm/vs/basic-languages/less/less.contribution.js";
import "monaco-editor/esm/vs/basic-languages/html/html.contribution.js";
import "monaco-editor/esm/vs/basic-languages/xml/xml.contribution.js";
import "monaco-editor/esm/vs/basic-languages/yaml/yaml.contribution.js";
import "monaco-editor/esm/vs/basic-languages/ini/ini.contribution.js";
import "monaco-editor/esm/vs/basic-languages/shell/shell.contribution.js";
import "monaco-editor/esm/vs/basic-languages/powershell/powershell.contribution.js";
import "monaco-editor/esm/vs/basic-languages/bat/bat.contribution.js";
import "monaco-editor/esm/vs/basic-languages/python/python.contribution.js";
import "monaco-editor/esm/vs/basic-languages/go/go.contribution.js";
import "monaco-editor/esm/vs/basic-languages/rust/rust.contribution.js";
import "monaco-editor/esm/vs/basic-languages/java/java.contribution.js";
import "monaco-editor/esm/vs/basic-languages/kotlin/kotlin.contribution.js";
import "monaco-editor/esm/vs/basic-languages/scala/scala.contribution.js";
import "monaco-editor/esm/vs/basic-languages/cpp/cpp.contribution.js";
import "monaco-editor/esm/vs/basic-languages/csharp/csharp.contribution.js";
import "monaco-editor/esm/vs/basic-languages/php/php.contribution.js";
import "monaco-editor/esm/vs/basic-languages/ruby/ruby.contribution.js";
import "monaco-editor/esm/vs/basic-languages/swift/swift.contribution.js";
import "monaco-editor/esm/vs/basic-languages/sql/sql.contribution.js";
import "monaco-editor/esm/vs/basic-languages/lua/lua.contribution.js";
import "monaco-editor/esm/vs/basic-languages/perl/perl.contribution.js";
import "monaco-editor/esm/vs/basic-languages/r/r.contribution.js";
import "monaco-editor/esm/vs/basic-languages/dart/dart.contribution.js";
import "monaco-editor/esm/vs/basic-languages/graphql/graphql.contribution.js";
import "monaco-editor/esm/vs/basic-languages/protobuf/protobuf.contribution.js";
import "monaco-editor/esm/vs/basic-languages/hcl/hcl.contribution.js";
import "monaco-editor/esm/vs/basic-languages/dockerfile/dockerfile.contribution.js";
import "monaco-editor/esm/vs/basic-languages/makefile/makefile.contribution.js";
import "monaco-editor/esm/vs/language/json/monaco.contribution.js";
import "monaco-editor/esm/vs/editor/contrib/find/browser/findController.js";
import {usePreferences} from "../../../preferences/Preferences";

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
  return (
    <div className="ws-monaco">
      <Editor
        height="100%"
        language={language}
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
