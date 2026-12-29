import {Button, CopyButton, MonacoEditor} from "@prism/ui";
import "@shared/editor/monaco";
import "monaco-editor/esm/vs/editor/contrib/find/browser/findController.js";
import "monaco-editor/esm/vs/editor/contrib/folding/browser/folding.js";
import "monaco-editor/esm/vs/language/json/monaco.contribution.js";
import {useState} from "react";
import type {editor} from "monaco-editor";
import {usePreferences} from "../../preferences/Preferences";
import {useUi} from "../../stores/ui";

export default function RunLogPayloadEditor({value}: {value: string}) {
  const {t, isDark} = usePreferences();
  const [instance, setInstance] = useState<editor.IStandaloneCodeEditor>();
  const handleError = useUi((state) => state.handle);
  return (
    <>
      <div style={{display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap"}}>
        <strong style={{marginInlineEnd: "auto", fontSize: 13}}>
          {t("事件载荷")} · JSON{t(" · 只读")}
        </strong>
        <Button
          size="small"
          disabled={!instance}
          onClick={() => {
            instance?.focus();
            instance?.trigger("toolbar", "actions.find", null);
          }}
        >
          {t("查找内容")}
        </Button>
        <CopyButton value={value} label={t("复制")} onError={handleError} />
      </div>
      <section>
        <MonacoEditor
          height="clamp(240px, 48vh, 640px)"
          language="json"
          value={value}
          theme={isDark ? "vs-dark" : "vs"}
          onMount={setInstance}
          loading={<pre>{value}</pre>}
          options={{
            ariaLabel: t("事件载荷"),
            readOnly: true,
            domReadOnly: true,
            automaticLayout: true,
            scrollBeyondLastLine: false,
            minimap: {enabled: false},
            lineNumbers: "on",
            lineNumbersMinChars: 3,
            folding: true,
            showFoldingControls: "always",
            foldingStrategy: "indentation",
            wordWrap: "on",
            wrappingIndent: "indent",
            tabSize: 2,
            fontSize: 13,
            lineHeight: 21,
            padding: {top: 10, bottom: 10},
            links: false,
            renderValidationDecorations: "off",
          }}
        />
      </section>
    </>
  );
}
