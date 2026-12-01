import {useRef,useState} from "react";
import {backupApi,type BackupImportResult} from "../../api";
import {usePreferences} from "../../preferences/Preferences";
import "./backup.css";

const labels: Readonly<Record<string,string>> = {
  agents:"Agent",
  skills:"技能",
  tools:"工具",
  policy_rules:"策略规则",
  conversations:"会话",
  messages:"消息",
  memories:"记忆",
  knowledge_bases:"知识库",
  knowledge_documents:"文档",
  cron_jobs:"定时任务",
};

interface Props {
  tenantId: string;
  onError: (error: unknown) => void;
  onRestored: () => void;
}

export function BackupPanel({tenantId,onError,onRestored}:Props) {
  const {t,language}=usePreferences();
  const input=useRef<HTMLInputElement>(null);
  const [file,setFile]=useState<File|null>(null);
  const [confirming,setConfirming]=useState(false);
  const [operation,setOperation]=useState<"download"|"restore"|null>(null);
  const [result,setResult]=useState<BackupImportResult|null>(null);
  const number=new Intl.NumberFormat(language);
  const categories=result
    ? [...new Set([...Object.keys(result.created),...Object.keys(result.skipped)])]
    : [];

  async function download() {
    setOperation("download");
    try { await backupApi.download(); }
    catch(error) { onError(error); }
    finally { setOperation(null); }
  }

  async function restore() {
    if(!file || !confirming || operation) return;
    setConfirming(false);
    setOperation("restore");
    setResult(null);
    try {
      setResult(await backupApi.restore(file));
      setFile(null);
      if(input.current) input.current.value="";
      onRestored();
    } catch(error) { onError(error); }
    finally { setOperation(null); }
  }

  return <section className="backup-panel" aria-labelledby="backup-heading" aria-busy={operation!==null}>
    <h3 id="backup-heading">{t("备份与恢复")}</h3>
    <p className="muted">{t("备份当前租户的配置与内容。API Key、运行记录和审计日志不包含在备份中。")}</p>
    <button className="ghost" type="button" disabled={operation!==null} onClick={download}>
      {t(operation==="download"?"正在生成备份…":"下载 JSON 备份")}
    </button>

    <div className="backup-restore">
      <label htmlFor="backup-file">{t("选择 JSON 备份文件")}</label>
      <input id="backup-file" className="field" ref={input} type="file" accept=".json,application/json"
        disabled={operation!==null} onChange={event=>{
          setFile(event.target.files?.[0] ?? null);
          setConfirming(false);
          setResult(null);
        }}/>
      <button className="ghost" type="button" disabled={!file || operation!==null || confirming}
        onClick={()=>setConfirming(true)}>
        {t(operation==="restore"?"正在导入…":"恢复备份")}
      </button>
    </div>

    {confirming && file && <div className="backup-confirmation">
      <p>{t("将「{0}」合并到租户「{1}」。同名技能与工具会跳过，导入的定时任务可能在之后执行。",
        file.name,tenantId)}</p>
      <div className="actions">
        <button className="primary" type="button" onClick={restore}>{t("确认导入")}</button>
        <button className="ghost" type="button" onClick={()=>setConfirming(false)}>{t("取消")}</button>
      </div>
    </div>}

    {result && <div>
      <p className="ok" role="status">{t("备份导入完成。")}</p>
      {categories.length>0 && <table className="table" aria-label={t("恢复统计")}>
        <thead><tr><th>{t("类型")}</th><th>{t("新增")}</th><th>{t("跳过")}</th></tr></thead>
        <tbody>{categories.map(category=><tr key={category}>
          <td>{t(labels[category] ?? category)}</td>
          <td>{number.format(result.created[category] ?? 0)}</td>
          <td>{number.format(result.skipped[category] ?? 0)}</td>
        </tr>)}</tbody>
      </table>}
    </div>}
  </section>;
}
