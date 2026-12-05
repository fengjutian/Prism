import Editor from "@monaco-editor/react";
import "../../shared/ui/monaco";
import "monaco-editor/esm/vs/editor/contrib/format/browser/formatActions.js";
import "monaco-editor/esm/vs/language/json/monaco.contribution.js";
import {usePreferences} from "../../preferences/Preferences";

export default function WorkflowJsonEditor({
  value,
  onChange,
}: {
  value: string;
  onChange: (value: string) => void;
}) {
  const {resolvedTheme, t} = usePreferences();
  return (
    <div style={{border: "1px solid var(--line)", borderRadius: 10, overflow: "hidden"}}>
      <Editor
        height="clamp(320px, 52vh, 620px)"
        language="json"
        value={value}
        theme={resolvedTheme === "dark" ? "vs-dark" : "vs"}
        onChange={(next) => onChange(next ?? "")}
        options={{
          ariaLabel: t("定义（JSON）"),
          automaticLayout: true,
          minimap: {enabled: false},
          tabSize: 2,
          insertSpaces: true,
          formatOnPaste: true,
          scrollBeyondLastLine: false,
          wordWrap: "on",
        }}
      />
    </div>
  );
}
