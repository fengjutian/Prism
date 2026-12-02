import {useCallback,useEffect,useState} from "react";
import {Button, Card, Descriptions, Empty, List, Select, Tag, Typography} from "../../shared/ui/kit";
import {api} from "../../api";
import type {Agent,Run,RunEvent} from "../../types";
import {shortId,time} from "../../shared/format";
import {usePreferences} from "../../preferences/Preferences";

const CONTEXT_SEGMENTS = [
  ["system","系统提示与注入"],
  ["conversation","对话"],
  ["tool_calls","工具调用"],
  ["tool_results","工具结果"],
  ["tool_definitions","工具定义"],
] as const;

function statusColor(status:string):string {
  if(status==="succeeded") return "success";
  if(status==="failed") return "error";
  return "default";
}

export function RunsPanel({agents,onError}:{agents:Agent[];onError:(err:unknown)=>void}) {
  const {t,language}=usePreferences();
  const [runs,setRuns]=useState<Run[]>([]);
  const [agentId,setAgentId]=useState("");
  const [selected,setSelected]=useState<Run|null>(null);
  const [events,setEvents]=useState<RunEvent[]>([]);
  const [loading,setLoading]=useState(true);
  const latestContext=events.filter(event=>event.type==="model.request"
    && event.payload.context_breakdown).at(-1)?.payload.context_breakdown;
  const context=latestContext && typeof latestContext==="object"
    ? latestContext as Record<string,unknown> : null;

  const reload=useCallback(async()=>{
    try { setRuns((await api.runs(agentId||undefined,30)).items); }
    catch(err) { onError(err); }
    finally { setLoading(false); }
  },[agentId,onError]);

  useEffect(()=>{ void reload(); },[reload]);

  async function open(run:Run){
    setSelected(run);
    try { setEvents((await api.runEvents(run.id)).items); }
    catch(err) { onError(err); }
  }

  return <div className="workspace-page">
    <div className="workspace-page-split">
      <Card size="small" title={t("运行记录")}
        extra={<Button onClick={()=>void reload()}>{t("刷新")}</Button>}>
        <Select value={agentId} onChange={setAgentId} style={{width:"100%",marginBottom:12}}
          aria-label={t("全部 Agent")}
          options={[{value:"",label:t("全部 Agent")},
            ...agents.map((item)=>({value:item.id,label:item.name}))]}/>
        <List loading={loading} dataSource={runs}
          locale={{emptyText:<Empty image={Empty.PRESENTED_IMAGE_SIMPLE}
            description={t("还没有运行记录。发一条消息即可产生。")}/>}}
          renderItem={(run)=><List.Item
            className={`run-item ${selected?.id===run.id?"active":""}`}
            onClick={()=>void open(run)}>
            <List.Item.Meta
              title={<span className="run-title">
                <Tag color={statusColor(run.status)}>{run.status}</Tag>
                <Typography.Text code>{shortId(run.id)}</Typography.Text>
              </span>}
              description={<Typography.Text type="secondary">{time(run.started_at,language)}</Typography.Text>}/>
          </List.Item>}/>
      </Card>

      <Card size="small"
        title={selected ? shortId(selected.id) : t("选择一条运行")}
        extra={selected&&<Tag color={statusColor(selected.status)}>
          {t("{0} · {1} 轮 · {2} 次工具调用", selected.status, selected.iterations, selected.tool_calls)}
        </Tag>}>
        {selected ? <>
          {selected.error_code&&<Typography.Paragraph>
            {t("错误：")}<Typography.Text type="danger">{selected.error_code}</Typography.Text>{" "}
            {selected.error_message}
          </Typography.Paragraph>}
          {context&&typeof context.total_chars==="number"&&<>
            <Typography.Title level={5}>
              {t("最近一轮上下文 ·")} {context.total_chars} {t("字符")}
            </Typography.Title>
            <Descriptions size="small" column={2} bordered
              items={CONTEXT_SEGMENTS.map(([key,label])=>({
                key,
                label:t(label),
                children:typeof context[key]==="number" ? String(context[key]) : "—",
              }))}/>
          </>}
          <Typography.Title level={5}>{t("事件流")}</Typography.Title>
          <List dataSource={events} locale={{emptyText:<Empty image={Empty.PRESENTED_IMAGE_SIMPLE}
            description={t("该运行没有事件。")}/>}}
            renderItem={(event)=><List.Item className="run-event">
              <div>
                <Typography.Text code>#{event.seq} {event.type}</Typography.Text>
                <Typography.Text type="secondary"> · {time(event.created_at,language)}</Typography.Text>
                <pre className="payload">{JSON.stringify(event.payload)}</pre>
              </div>
            </List.Item>}/>
        </> : <Empty image={Empty.PRESENTED_IMAGE_SIMPLE}
          description={t("从左侧选择一条运行记录，查看它做过什么。")}/>}
      </Card>
    </div>
  </div>;
}
