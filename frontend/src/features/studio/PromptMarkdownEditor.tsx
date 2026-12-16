import {MonacoEditor as Editor} from "@prism/ui";
import "@shared/editor/monaco";
import "monaco-editor/esm/vs/basic-languages/markdown/markdown.contribution.js";
import "monaco-editor/esm/vs/editor/contrib/find/browser/findController.js";
import {usePreferences} from "../../preferences/Preferences";

export default function PromptMarkdownEditor({
  value,
  readOnly,
  onChange,
}: {
  value: string;
  readOnly: boolean;
  onChange: (value: string) => void;
}) {
  const {isDark, t} = usePreferences();
  return (
    <div style={{minWidth: 0, border: "1px solid var(--line)", borderRadius: 9, overflow: "hidden"}}>
      <Editor
        height="clamp(260px, 46vh, 540px)"
        language="markdown"
        theme={isDark ? "vs-dark" : "vs"}
        value={value}
        onChange={(next) => onChange(next ?? "")}
        options={{
          ariaLabel: t("系统提示词"),
          readOnly,
          automaticLayout: true,
          wordWrap: "on",
          minimap: {enabled: false},
          scrollBeyondLastLine: false,
          scrollbar: {alwaysConsumeMouseWheel: false},
        }}
      />
    </div>
  );
}
