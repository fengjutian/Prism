import {useState} from "react";
import {Alert, Button, Input, Space, Table, Typography, Upload} from "antd";
import type {TableColumnsType, UploadProps} from "antd";
import {UploadOutlined} from "@ant-design/icons";
import {backupApi,type BackupImportResult} from "../../api";
import {usePreferences} from "../../preferences/Preferences";

const labels:Readonly<Record<string,string>>={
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
  tenantId:string;
  onError:(error:unknown)=>void;
  onRestored:()=>void;
}

export function BackupPanel({tenantId,onError,onRestored}:Props) {
  const {t,language}=usePreferences();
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
    if(!file||!confirming||operation) return;
    setConfirming(false);
    setOperation("restore");
    setResult(null);
    try {
      setResult(await backupApi.restore(file));
      setFile(null);
      onRestored();
    } catch(error) { onError(error); }
    finally { setOperation(null); }
  }

  const uploadProps:UploadProps={
    accept:".json,application/json",
    multiple:false,
    showUploadList:false,
    disabled:operation!==null,
    beforeUpload:(next)=>{
      setFile(next as File);
      setConfirming(false);
      setResult(null);
      return false;
    },
  };

  const columns:TableColumnsType<{category:string;created:number;skipped:number}>=[
    {title:t("类型"),dataIndex:"category",key:"category",
      render:(value:string)=>t(labels[value]??value)},
    {title:t("新增"),dataIndex:"created",key:"created",width:100,
      render:(value:number)=>number.format(value)},
    {title:t("跳过"),dataIndex:"skipped",key:"skipped",width:100,
      render:(value:number)=>number.format(value)},
  ];

  const rows=categories.map((category)=>({
    category,
    created:result?.created[category]??0,
    skipped:result?.skipped[category]??0,
  }));

  return <section className="backup-panel" aria-labelledby="backup-heading" aria-busy={operation!==null}>
    <Typography.Title level={5} id="backup-heading">{t("备份与恢复")}</Typography.Title>
    <Typography.Paragraph type="secondary">
      {t("备份当前租户的配置与内容。API Key、运行记录和审计日志不包含在备份中。")}
    </Typography.Paragraph>
    <Button onClick={()=>void download()} loading={operation==="download"} disabled={operation!==null}>
      {t(operation==="download"?"正在生成备份…":"下载 JSON 备份")}
    </Button>

    <div className="backup-restore">
      <label className="muted" htmlFor="backup-file">{t("选择 JSON 备份文件")}</label>
      <Space wrap>
        <Upload {...uploadProps}>
          <Button icon={<UploadOutlined/>} disabled={operation!==null}>{t("选择文件")}</Button>
        </Upload>
        {file&&<Typography.Text type="secondary">{file.name}</Typography.Text>}
        <Button disabled={!file||operation!==null||confirming}
          onClick={()=>setConfirming(true)}>
          {t(operation==="restore"?"正在导入…":"恢复备份")}
        </Button>
      </Space>
    </div>

    {confirming&&file&&<Alert type="warning" showIcon style={{marginTop:12}}
      message={t("确认导入备份")}
      description={t("将「{0}」合并到租户「{1}」。同名技能与工具会跳过，导入的定时任务可能在之后执行。",
        file.name,tenantId)}
      action={<Space direction="vertical">
        <Button type="primary" size="small" onClick={()=>void restore()}>{t("确认导入")}</Button>
        <Button size="small" onClick={()=>setConfirming(false)}>{t("取消")}</Button>
      </Space>}/>}

    {result&&<div>
      <Alert type="success" showIcon style={{marginTop:12}} message={t("备份导入完成。")}/>
      {rows.length>0&&<Table rowKey="category" size="small" style={{marginTop:12}}
        columns={columns} dataSource={rows} pagination={false}/>}
    </div>}
  </section>;
}
