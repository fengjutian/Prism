import {useCallback,useEffect,useState} from "react";
import {Button, Card, Descriptions, Empty, List, Select, Tag, Typography} from "../../shared/ui/kit";
import {api} from "../../api";
import type {Agent,ContextBreakdown,Run,RunEvent} from "../../types";
import {shortId,time} from "../../shared/format";
import {usePreferences} from "../../preferences/Preferences";

/** 上下文占用的字符口径分项（预算口径）。 */
const CONTEXT_SEGMENTS = [
  ["system_chars","系统提示与注入"],
  ["history_chars","对话历史"],
  ["tool_result_chars","工具结果"],
  ["overhead_chars","结构开销"],
  ["tool_spec_chars","工具定义"],
] as const;

/** 同一份占用的 token 估算口径分项（与上面一一对应）。 */
const CONTEXT_SEGMENTS_TOKENS = [
  ["system_tokens","系统提示与注入"],
  ["history_tokens","对话历史"],
  ["tool_result_tokens","工具结果"],
  ["overhead_tokens","结构开销"],
  ["tool_spec_tokens","工具定义"],
] as const;

/** 缺字段时显示「—」，不显示 0——「不知道」不是「零」。 */
function orDash(value:unknown):string {
  return typeof value==="number" ? String(value) : "—";
}

/**
 * 从运行事件里取出上下文分解。
 *
 * payload 来自服务端，字段可能缺（比如服务端没开启 token 估算），
 * 所以这里只认「长得像分解」的那份，其余一律当作没有。
 */
function asContextBreakdown(value:unknown):ContextBreakdown|null {
  if(!value||typeof value!=="object") return null;
  const record=value as Partial<ContextBreakdown>;
  if(typeof record.request_chars!=="number"||typeof record.used_chars!=="number") return null;
  return record as ContextBreakdown;
}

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
    && event.payload.context).at(-1)?.payload.context;
  const context=asContextBreakdown(latestContext);
  // token 字段整组缺失＝服务端没开估算：这时不铺一张全是「—」的表。
  const hasTokens=context
    ? CONTEXT_SEGMENTS_TOKENS.some(([key])=>typeof context[key]==="number")
    : false;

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
          {context&&<>
            <Typography.Title level={5}>
              {t("最近一轮上下文 ·")} {orDash(context.request_chars)} {t("字符")}
              {" · "}{orDash(context.request_tokens)} {t("token（估算）")}
            </Typography.Title>
            <Descriptions size="small" column={2} bordered
              items={CONTEXT_SEGMENTS.map(([key,label])=>({
                key,
                label:t(label),
                children:orDash(context[key]),
              }))}/>
            {hasTokens&&<>
              <Typography.Title level={5}>{t("token 占用（估算）")}</Typography.Title>
              <Descriptions size="small" column={2} bordered
                items={CONTEXT_SEGMENTS_TOKENS.map(([key,label])=>({
                  key,
                  label:t(label),
                  children:orDash(context[key]),
                }))}/>
            </>}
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
