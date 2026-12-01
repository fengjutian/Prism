import {useState} from "react";
import {Alert, Button, Select, Space, Typography, Upload} from "antd";
import type {UploadProps} from "antd";
import {UploadOutlined} from "@ant-design/icons";
import {memoryTransferApi} from "../../api";
import {usePreferences} from "../../preferences/Preferences";
import type {Agent} from "../../types";

export function MemoryTransfer({agents,onError,onImported}:{
  agents:Agent[];onError:(error:unknown)=>void;onImported:()=>void;
}) {
  const {t}=usePreferences();
  const [agentId,setAgentId]=useState("");
  const [file,setFile]=useState<File|null>(null);
  const [operation,setOperation]=useState<"export"|"import"|null>(null);
  const [summary,setSummary]=useState<{created:number;skipped:number}|null>(null);
  const agent=agents.find(item=>item.id===agentId);
  const busy=operation!==null;

  async function download() {
    if(!agent||busy) return;
    setOperation("export");
    try { await memoryTransferApi.download(agent.id); }
    catch(error) { onError(error); }
    finally { setOperation(null); }
  }

  async function upload() {
    if(!agent||!file||busy) return;
    setSummary(null);
    setOperation("import");
    try {
      setSummary(await memoryTransferApi.upload(agent.id,file));
      setFile(null);
      onImported();
    } catch(error) { onError(error); }
    finally { setOperation(null); }
  }

  const uploadProps:UploadProps={
    accept:".json,application/json",
    multiple:false,
    showUploadList:false,
    disabled:!agent||busy,
    beforeUpload:(next)=>{ setFile(next as File); setSummary(null); return false; },
  };

  return <section className="memory-transfer" aria-labelledby="memory-transfer-heading" aria-busy={busy}>
    <Typography.Title level={5} id="memory-transfer-heading">{t("Agent 记忆迁移")}</Typography.Title>
    <Typography.Paragraph type="secondary">
      {t("只迁移所选 Agent 的专属记忆。导入为追加，重复条目跳过。")}
    </Typography.Paragraph>
    <div className="stack">
      <Select value={agent?.id ?? ""} style={{width:"100%"}} disabled={busy}
        placeholder={t("选择 Agent")} aria-label={t("选择 Agent")}
        onChange={(value)=>{ setAgentId(value); setFile(null); setSummary(null); }}
        options={agents.map((item)=>({value:item.id,label:item.name}))}/>
      <Button disabled={!agent||busy} loading={operation==="export"} onClick={()=>void download()}>
        {t(operation==="export"?"正在导出…":"导出记忆 JSON")}
      </Button>
      <Space wrap>
        <Upload {...uploadProps}>
          <Button icon={<UploadOutlined/>} disabled={!agent||busy}>{t("选择记忆 JSON 文件")}</Button>
        </Upload>
        {file&&<Typography.Text type="secondary">{file.name}</Typography.Text>}
        <Button type="primary" disabled={!agent||!file||busy} loading={operation==="import"}
          onClick={()=>void upload()}>
          {t("导入到 {0}",agent?.name ?? "Agent")}
        </Button>
      </Space>
    </div>
    {summary&&<Alert type="success" showIcon style={{marginTop:10}}
      message={t("已新增 {0} 条，跳过 {1} 条。",summary.created,summary.skipped)}/>}
  </section>;
}
