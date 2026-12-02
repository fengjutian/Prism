import Editor, {loader} from "@monaco-editor/react";
import * as monaco from "monaco-editor/esm/vs/editor/editor.api.js";
import "monaco-editor/esm/vs/editor/contrib/format/browser/formatActions.js";
import "monaco-editor/esm/vs/language/json/monaco.contribution.js";
import EditorWorker from "monaco-editor/esm/vs/editor/editor.worker.js?worker";
import JsonWorker from "monaco-editor/esm/vs/language/json/json.worker.js?worker";
import {usePreferences} from "../../preferences/Preferences";

self.MonacoEnvironment = {
  getWorker: (_id, label) => label === "json" ? new JsonWorker() : new EditorWorker(),
};
loader.config({monaco});

export default function WorkflowJsonEditor({value,onChange}:{
  value:string;onChange:(value:string)=>void;
}) {
  const {resolvedTheme,t}=usePreferences();
  return <div style={{border:"1px solid var(--line)",borderRadius:10,overflow:"hidden"}}>
    <Editor height="clamp(320px, 52vh, 620px)" language="json" value={value}
      theme={resolvedTheme==="dark"?"vs-dark":"vs"}
      onChange={(next)=>onChange(next ?? "")}
      options={{
        ariaLabel:t("定义（JSON）"), automaticLayout:true, minimap:{enabled:false},
        tabSize:2, insertSpaces:true, formatOnPaste:true, scrollBeyondLastLine:false,
        wordWrap:"on",
      }}/>
  </div>;
}
