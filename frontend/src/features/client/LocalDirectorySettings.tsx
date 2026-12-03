import {useState} from "react";
import {FolderOpen} from "lucide-react";
import {Alert,Button} from "../../shared/ui/kit";
import {isTauri} from "../../desktop/runtime";
import {usePreferences} from "../../preferences/Preferences";

const storageKey="agent-platform.local-directory";

export function LocalDirectorySettings() {
  const {t}=usePreferences();
  const [path,setPath]=useState(()=>localStorage.getItem(storageKey) ?? "");
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");

  async function run(action:"choose"|"open") {
    setBusy(true);
    setError("");
    try {
      const {invoke}=await import("@tauri-apps/api/core");
      if(action==="open") {
        await invoke("open_local_directory",{path});
      } else {
        const chosen=await invoke<string|null>("choose_local_directory");
        if(chosen!==null) {
          localStorage.setItem(storageKey,chosen);
          setPath(chosen);
        }
      }
    } catch {
      setError(t(action==="open"?"无法打开目录，请检查目录是否仍然存在。":"无法选择本地目录。"));
    } finally {
      setBusy(false);
    }
  }

  return <>
    <div className="settings-section-head">
      <span className="settings-section-icon"><FolderOpen size={18}/></span>
      <div>
        <h2>{t("本地目录")}</h2>
        <p>{t("选择一个文件夹，用来存放文件、代码和资料。目录路径仅保存在当前设备。")}</p>
      </div>
    </div>
    {isTauri() ? <div className="settings-server-row">
      <code style={{minWidth:0,overflowWrap:"anywhere"}}>{path||t("尚未选择目录")}</code>
      <div className="settings-server-actions">
        {path&&<Button disabled={busy} onClick={()=>void run("open")}>{t("打开目录")}</Button>}
        <Button type="primary" disabled={busy} onClick={()=>void run("choose")}>{t("选择目录")}</Button>
      </div>
    </div> : <Alert type="info" message={t("本地目录设置仅在桌面客户端可用。")}/>}
    {error&&<Alert type="error" message={error}/>}
  </>;
}
