import {useCallback,useEffect,useState} from "react";
import {Button, Card, Empty, Input, Select, Space, Table, Tag, Tooltip} from "../../shared/ui/kit";
import type {TableColumnsType} from "../../shared/ui/kit";
import {DeleteOutlined, PauseCircleOutlined, PlayCircleOutlined} from "@ant-design/icons";
import {api} from "../../api";
import type {Agent,CronJob} from "../../types";
import {time} from "../../shared/format";
import {usePreferences} from "../../preferences/Preferences";

export function CronPanel({agents,onError}:{agents:Agent[];onError:(err:unknown)=>void}) {
  const {t,language}=usePreferences();
  const [agentId,setAgentId]=useState(agents[0]?.id ?? "");
  const [jobs,setJobs]=useState<CronJob[]>([]);
  const [loading,setLoading]=useState(true);
  const [busy,setBusy]=useState(false);
  const [name,setName]=useState(t("每日汇报"));
  const [prompt,setPrompt]=useState(t("用三句话总结今天的进展。"));
  const [schedule,setSchedule]=useState("0 9 * * *");

  useEffect(()=>{ if(!agentId&&agents[0]) setAgentId(agents[0].id); },[agentId,agents]);

  const reload=useCallback(async()=>{
    if(!agentId) return;
    try { setJobs((await api.cronJobs(agentId)).items); }
    catch(err) { onError(err); }
    finally { setLoading(false); }
  },[agentId,onError]);

  useEffect(()=>{ void reload(); },[reload]);

  async function create(){
    if(!agentId||!prompt.trim()||!schedule.trim()) return;
    setBusy(true);
    try{
      await api.createCronJob(agentId,{name:name.trim()||"scheduled job",prompt:prompt.trim(),schedule:schedule.trim()});
      await reload();
    }catch(err){onError(err);}
    finally{setBusy(false);}
  }

  async function toggle(job:CronJob){
    setBusy(true);
    try{ await api.updateCronJob(job.id,{enabled:!job.enabled}); await reload(); }
    catch(err){onError(err);}
    finally{setBusy(false);}
  }

  async function runNow(job:CronJob){
    setBusy(true);
    try{ await api.runCronJobNow(job.id); await reload(); }
    catch(err){onError(err);}
    finally{setBusy(false);}
  }

  async function remove(job:CronJob){
    setBusy(true);
    try{ await api.deleteCronJob(job.id); await reload(); }
    catch(err){onError(err);}
    finally{setBusy(false);}
  }

  const columns:TableColumnsType<CronJob>=[
    {title:t("名称"),dataIndex:"name",key:"name",ellipsis:true},
    {title:t("表达式"),dataIndex:"schedule",key:"schedule",width:110,
      render:(value:string)=><code>{value}</code>},
    {title:t("下次执行"),dataIndex:"next_run_at",key:"next_run_at",width:150,
      render:(value:string)=><span className="muted small">{time(value,language)}</span>},
    {title:t("上次状态"),dataIndex:"last_status",key:"last_status",width:96,
      render:(value:string|null)=>value
        ? <Tag color={value==="succeeded"?"success":"error"}>{value}</Tag>
        : <Tag>{t("未执行")}</Tag>},
    {title:"",key:"actions",width:112,align:"right",
      render:(_,job)=><Space size={0}>
        <Tooltip title={t("立即执行")}>
          <Button size="small" type="text" icon={<PlayCircleOutlined/>}
            aria-label={t("立即执行")} disabled={busy} onClick={()=>void runNow(job)}/>
        </Tooltip>
        <Tooltip title={job.enabled?t("停用"):t("启用")}>
          <Button size="small" type="text"
            icon={job.enabled?<PauseCircleOutlined/>:<PlayCircleOutlined/>}
            aria-label={job.enabled?t("停用"):t("启用")} disabled={busy}
            onClick={()=>void toggle(job)}/>
        </Tooltip>
        <Tooltip title={t("删除")}>
          <Button size="small" type="text" danger icon={<DeleteOutlined/>}
            aria-label={t("删除")} disabled={busy} onClick={()=>void remove(job)}/>
        </Tooltip>
      </Space>},
  ];

  return <div className="workspace-page">
    <div className="workspace-page-split">
      <Card size="small" title={t("新建定时任务")}>
        <div className="stack">
          <Select value={agentId} onChange={setAgentId} style={{width:"100%"}} aria-label={t("选择 Agent")}
            options={agents.map((item)=>({value:item.id,label:item.name}))}/>
          <Input value={name} onChange={(event)=>setName(event.target.value)} placeholder={t("任务名称")}/>
          <Input value={schedule} onChange={(event)=>setSchedule(event.target.value)}
            placeholder={t("cron 表达式，例如 0 9 * * *")}/>
          <Input.TextArea rows={3} value={prompt} onChange={(event)=>setPrompt(event.target.value)}
            placeholder={t("每次执行时发给 Agent 的提示词")}/>
          <small className="muted">{t("5 段 cron（分 时 日 月 周），按 UTC 解释；也支持 @daily / @hourly。")}</small>
          <Button type="primary" disabled={busy||!prompt.trim()||!schedule.trim()}
            onClick={()=>void create()}>{t("创建任务")}</Button>
        </div>
      </Card>

      <Card size="small" title={t("定时任务")}
        extra={<span className="muted">{t("由服务端调度循环触发，进程停止则不会执行")}</span>}>
        <Table<CronJob> rowKey="id" size="small" columns={columns} dataSource={jobs}
          loading={loading} pagination={false} scroll={{x:600}}
          locale={{emptyText:<Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t("还没有定时任务。")}/>}}/>
      </Card>
    </div>
  </div>;
}
