import {useEffect,useRef,useState} from "react";
import {Alert, Button, Input, Space, Tag, Typography} from "../shared/ui/kit";
import {TerminalSquare} from "lucide-react";
import {api} from "../api";
import {usePreferences} from "../preferences/Preferences";
import {useUi} from "../stores/ui";
import "./terminal.css";

interface Entry {
  id:number;
  command:string;
  stdout:string;
  stderr:string;
  status:string;
  exitCode:number|null;
  durationMs:number;
  truncated:boolean;
}

/**
 * 受控命令控制台。
 *
 * 只允许白名单命令（ls / cat / grep / find …），每次执行都是一个**独立容器**：
 * 命令之间不保留工作区状态。这里不是 shell——`; | & $ > <` 与换行都会被拒绝。
 */
export function TerminalPage() {
  const {t}=usePreferences();
  const handle=useUi((state)=>state.handle);
  const [catalog,setCatalog]=useState<string[]>([]);
  const [command,setCommand]=useState("");
  const [entries,setEntries]=useState<Entry[]>([]);
  const [busy,setBusy]=useState(false);
  const endRef=useRef<HTMLDivElement>(null);

  useEffect(()=>{
    void api.terminalCommands()
      .then((value)=>setCatalog(value.allowed_commands))
      .catch((error)=>handle(error));
  },[handle]);

  useEffect(()=>{
    endRef.current?.scrollIntoView({block:"end"});
  },[entries]);

  async function run() {
    const text=command.trim();
    if(!text||busy) return;
    setBusy(true);
    try {
      const result=await api.terminalExec(text);
      setEntries((current)=>[...current,{
        id:Date.now(),
        command:text,
        stdout:result.stdout,
        stderr:result.stderr,
        status:result.status,
        exitCode:result.exit_code,
        durationMs:result.duration_ms,
        truncated:result.stdout_truncated||result.stderr_truncated,
      }].slice(-50));
      setCommand("");
    } catch(error) { handle(error); }
    finally { setBusy(false); }
  }

  return <div className="workspace-page terminal-page">
    <Alert type="info" showIcon
      message={t("这是受控命令控制台，不是任意 shell。")}
      description={t("命令之间不保留工作区状态；每次执行都起一个干净容器，并写审计。")}/>
    <div className="terminal-shell" role="log" aria-live="polite">
      {entries.length===0&&<p className="muted">{t("试试 ls、cat README.md、grep -r todo .")}</p>}
      {entries.map((entry)=><div key={entry.id} className="terminal-entry">
        <div className="terminal-line">
          <span className="terminal-prompt">$</span>
          <code>{entry.command}</code>
          <Tag color={entry.exitCode===0?"success":"error"}>
            {entry.exitCode===null?entry.status:`exit ${entry.exitCode}`}
          </Tag>
          <span className="muted">{entry.durationMs} ms</span>
        </div>
        {entry.stdout&&<pre className="terminal-out">{entry.stdout}</pre>}
        {entry.stderr&&<pre className="terminal-err">{entry.stderr}</pre>}
        {entry.truncated&&<div className="muted">{t("输出已截断")}</div>}
      </div>)}
      <div ref={endRef}/>
    </div>
    <div className="terminal-input">
      <span aria-hidden="true"><TerminalSquare size={16}/></span>
      <Input value={command} disabled={busy} placeholder={t("输入白名单命令，Enter 执行")}
        onChange={(event)=>setCommand(event.target.value)}
        onKeyDown={(event)=>{ if(event.key==="Enter"&&!event.nativeEvent.isComposing) void run(); }}/>
      <Button type="primary" loading={busy} onClick={()=>void run()}>{t("执行")}</Button>
    </div>
    <Space wrap size={[6,6]} className="terminal-catalog">
      {catalog.map((name)=><button key={name} type="button" className="terminal-chip"
        onClick={()=>setCommand(name+" ")}>{name}</button>)}
    </Space>
    <Typography.Paragraph type="secondary" style={{marginTop:10}}>
      {t("工作区为只读；需要写文件请用产物/执行器工具，而不是终端。")}
    </Typography.Paragraph>
  </div>;
}
