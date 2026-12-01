import {usePreferences} from "../../preferences/Preferences";
import {useCallback,useEffect,useState} from "react";
import {api} from "../../api";
import type {Agent,Run,RunEvent} from "../../types";
import {shortId,time} from "../../shared/format";

const CONTEXT_SEGMENTS = [
  ["system","系统提示与注入"],
  ["conversation","对话"],
  ["tool_calls","工具调用"],
  ["tool_results","工具结果"],
  ["tool_definitions","工具定义"],
] as const;

export function RunsPanel({agents,onError}:{agents:Agent[];onError:(err:unknown)=>void}) {
  const {t,language}=usePreferences();
  const [runs,setRuns]=useState<Run[]>([]);
  const [agentId,setAgentId]=useState("");
  const [selected,setSelected]=useState<Run|null>(null);
  const [events,setEvents]=useState<RunEvent[]>([]);
  const latestContext = events.filter(event=>event.type==="model.request"
    && event.payload.context_breakdown).at(-1)?.payload.context_breakdown;
  const context = latestContext && typeof latestContext==="object"
    ? latestContext as Record<string,unknown> : null;
  const [loading,setLoading]=useState(true);

  const reload = useCallback(async () => {
    try { setRuns((await api.runs(agentId || undefined,30)).items); }
    catch(err) { onError(err); }
    finally { setLoading(false); }
  },[agentId,onError]);

  useEffect(() => { reload(); },[reload]);

  async function open(run:Run) {
    setSelected(run);
    try { setEvents((await api.runEvents(run.id)).items); }
    catch(err) { onError(err); }
  }

  return <div className="layout panel-layout">
    <section className="sessions">
      <h3>{t("运行记录")}</h3>
      <select className="field" value={agentId} onChange={e => setAgentId(e.target.value)}>
        <option value="">{t("全部 Agent")}</option>
        {agents.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
      </select>
      <button className="ghost" onClick={reload}>{t("刷新")}</button>
      {runs.map(run => <button key={run.id} className={`session ${selected?.id===run.id?"active":""}`} onClick={() => open(run)}>
        <span className={run.status==="succeeded"?"ok":run.status==="failed"?"no":"muted"}>●</span> {shortId(run.id)}
        <small className="muted"> · {time(run.started_at,language)}</small>
      </button>)}
      {!runs.length && <p className="muted">{loading ? t("加载中…") : t("还没有运行记录。发一条消息即可产生。")}</p>}
    </section>

    <section className="chat">
      <div className="chat-head">
        <div><b>{selected ? shortId(selected.id) : t("选择一条运行")}</b>
          <small>{selected ? t("{0} · {1} 轮 · {2} 次工具调用", selected.status, selected.iterations, selected.tool_calls) : t("查看事件流")}</small>
        </div>
        <span>● {selected?.status ?? "idle"}</span>
      </div>
      <div className="panel-body">
        {selected && <>
          {selected.error_code && <p className="muted">{t("错误：")}<span className="no">{selected.error_code}</span> {selected.error_message}</p>}
          {context && typeof context.total_chars==="number" && <>
            <h3>{t("最近一轮上下文 ·")} {context.total_chars} {t("字符")}</h3>
            <ul>
              {CONTEXT_SEGMENTS.map(([key,label])=><li key={key}>
                {t(label)}:{typeof context[key]==="number" ? String(context[key]) : "—"}
              </li>)}
            </ul>
          </>}
          <h3>{t("事件流")}</h3>
          <ol className="feed">
            {events.map(event => <li key={event.id}>
              <code>#{event.seq} {event.type}</code>
              <small className="muted"> · {time(event.created_at,language)}</small>
              <pre className="payload">{JSON.stringify(event.payload)}</pre>
            </li>)}
          </ol>
          {!events.length && <p className="muted">{t("该运行没有事件。")}</p>}
        </>}
        {!selected && <p className="muted">{t("从左侧选择一条运行记录，查看它做过什么。")}</p>}
      </div>
    </section>
  </div>;
}
