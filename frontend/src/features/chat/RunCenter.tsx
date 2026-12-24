import {Button, Disclosure, DisclosureSummary, Tag} from "@prism/ui";
import {useEffect, useState} from "react";
import {api, request} from "../../api";
import {usePreferences} from "../../preferences/Preferences";
import type {Conversation, Run, RunEvent, ToolInvocation} from "../../types";
import {notificationsKey} from "./taskState";
import {RunSnapshots} from "./RunSnapshots";
import {RunDiff} from "./RunDiff";
import {RunObservability} from "./RunObservability";
import {RunDelivery} from "./RunDelivery";
import {useChat} from "../../stores/chat";

type Gate = {state: "running" | "pausing" | "paused" | "recoverable"};
export function PauseControl({id, runId}: {id: string; runId: string}) {
  const en = usePreferences().language === "en";
  const [gate, setGate] = useState<Gate["state"]>("running");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const path = `/conversations/${encodeURIComponent(id)}/runs/${encodeURIComponent(runId)}/pause`;
  useEffect(() => {
    if (saving) return;
    const abort = new AbortController();
    const check = async () => {
      try {
        const result = await request<Gate>(path, {signal: abort.signal});
        if (!abort.signal.aborted) {
          setGate(result.state);
          setError("");
        }
      } catch {
        if (!abort.signal.aborted && gate !== "running")
          setError(en ? "Unable to confirm pause status." : "暂时无法确认暂停状态。");
      }
    };
    void check();
    const timer = setInterval(check, gate === "pausing" ? 1500 : 12000);
    return () => {
      clearInterval(timer);
      abort.abort();
    };
  }, [path, saving, gate, en]);
  async function toggle() {
    setSaving(true);
    setError("");
    try {
      if (gate === "recoverable") {
        await request(path.replace(/pause$/, "recover"), {method: "POST"});
        setGate("running");
        return;
      }
      const result = await request<Gate>(path, {
        method: "PUT",
        body: JSON.stringify({paused: gate === "running"}),
      });
      setGate(result.state);
    } catch (e) {
      setError(String(e));
    } finally {
      setSaving(false);
    }
  }
  return (
    <div className="run-watch">
      <small role="status">
        {error ||
          (saving && gate === "recoverable" && (en ? "Resuming saved work…" : "正在从已保存的步骤恢复…")) ||
          (gate === "recoverable"
            ? en
              ? "Worker stopped after a saved step."
              : "执行进程已退出，可从已保存的工具结果继续。"
            : gate === "paused"
              ? en
                ? "Paused on server. Keep the worker running."
                : "已在服务端暂停，重启服务会丢失暂停现场。"
              : gate === "pausing"
                ? en
                  ? "Waiting for the current step…"
                  : "等待当前步骤结束后暂停…"
                : en
                  ? "Running in background"
                  : "后台执行中")}
      </small>
      <Button size="small" disabled={saving} onClick={() => void toggle()}>
        {gate === "recoverable"
          ? en
            ? "Recover"
            : "断点续跑"
          : gate === "running"
            ? en
              ? "Pause"
              : "暂停任务"
            : gate === "pausing"
              ? en
                ? "Cancel pause"
                : "取消暂停"
              : en
                ? "Resume"
                : "继续任务"}
      </Button>
    </div>
  );
}

const intentions: [RegExp, string][] = [
  [/https?:\/\/|网页|网站|浏览器|\bbrowse\b/i, "browser.navigate"],
  [/页面结构|抓取网页|\bdom\b/i, "browser.dom_tree"],
  [/(?:新建|创建|生成|create).{0,12}(?:文件|目录|file|folder)/i, "local_directory.create"],
  [/(?:修改|编辑|写入|更新|edit|modify).{0,14}(?:文件|代码|file|code)/i, "local_directory.modify"],
  [/预览网页|启动预览|\bpreview\b/i, "workspace.preview.start"],
  [/运行测试|执行命令|终端|\b(shell|powershell|npm|pytest|bash)\b/i, "shell.exec"],
];
export function suggestedTools(input: string) {
  return intentions
    .filter(([pattern, name]) => pattern.test(input) || input.includes(name))
    .map(([, name]) => name);
}
type Check = {name: string; stage: string; reason: string};
export function PromptPreflight({conversation, input}: {conversation: Conversation; input: string}) {
  const en = usePreferences().language === "en";
  const names = suggestedTools(input).join(",");
  const [checks, setChecks] = useState<Check[]>([]);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    setFailed(false);
    setChecks([]);
    if (!names) return;
    const controller = new AbortController();
    const params = new URLSearchParams({mode: conversation.mode, conversation_id: conversation.id});
    const timer = setTimeout(() => {
      request<{checks: Check[]}>(
        `/agents/${encodeURIComponent(conversation.agent_id)}/replication-preflight?${params}`,
        {signal: controller.signal},
      )
        .then((result) => {
          if (!controller.signal.aborted)
            setChecks(result.checks.filter((c) => names.split(",").includes(c.name)));
        })
        .catch(() => {
          if (!controller.signal.aborted) setFailed(true);
        });
    }, 350);
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [conversation.agent_id, conversation.id, conversation.mode, names]);
  if (!names || (!checks.length && !failed)) return null;
  const limited = checks.filter((c) => c.stage !== "ready");
  return (
    <div className="run-watch">
      <Disclosure>
        <DisclosureSummary>
          {en ? "Suggested tool checks" : "可能用到的工具"} ·{" "}
          {failed
            ? en
              ? "Unavailable"
              : "暂时无法预检"
            : limited.length
              ? (en ? "Needs attention" : "需留意") + " " + limited.length
              : (en ? "Ready" : "可用") + " " + checks.length}
        </DisclosureSummary>
        {checks.map((c) => (
          <div key={c.name}>
            <Tag color={c.stage === "ready" ? "success" : "warning"}>{c.name}</Tag>{" "}
            {c.stage === "ready" ? (en ? "Ready" : "可用") : c.reason}
          </div>
        ))}
        <small>
          {en
            ? "Actual calls still require runtime authorization."
            : "仅按草稿关键词预判，实际调用时仍需通过权限检查。"}
        </small>
      </Disclosure>
    </div>
  );
}

export function reviewFailure(run: Run, calls: ToolInvocation[], en = false) {
  const failures = calls.filter((c) => ["error", "denied", "failed", "rejected"].includes(c.status));
  const last = failures.at(-1);
  const code = [run.error_code, run.error_message, last?.status, last?.error_code, last?.error_message].join(
    " ",
  );
  const advice = /denied|rejected|approval|permission|授权|权限/i.test(code)
    ? en
      ? "Check tool bindings and approval policy before retrying."
      : "核对工具绑定、权限与审批记录，授权前不要重试。"
    : /timeout|deadline|超时/i.test(code)
      ? en
        ? "Check model availability and saved results before continuing."
        : "检查模型可用性与已保存结果，确认未完成部分后再继续。"
      : /quota|budget|limit|配额|超限/i.test(code)
        ? en
          ? "Check usage limits and split the task."
          : "检查预算或配额，拆分超出限制的任务。"
        : /not_found|no such file|不存在/i.test(code)
          ? en
            ? "Verify the file path and work directory."
            : "检查文件路径和工作目录是否正确。"
          : en
            ? "Inspect the last event and verify prior writes before continuing."
            : "查看最后事件，核实已经发生的写入，再决定如何继续。";
  return {
    last,
    advice,
    failures: failures.length,
    successes: calls.filter((c) => c.status === "succeeded").length,
  };
}

export function Timeline({run, en}: {run: Run; en: boolean}) {
  const [events, setEvents] = useState<RunEvent[]>([]);
  const [calls, setCalls] = useState<ToolInvocation[]>([]);
  const [index, seek] = useState(0);
  const [playing, play] = useState(false);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [truncated, setTruncated] = useState(false);
  const [revision, refresh] = useState(0);
  // biome-ignore lint/correctness/useExhaustiveDependencies: Manual refresh resets the event snapshot.
  useEffect(() => {
    let valid = true;
    let timer: ReturnType<typeof setTimeout>;
    let snapshot: RunEvent[] = [];
    let total = 0;
    setLoading(true);
    setError("");
    play(false);
    async function update() {
      try {
        const list = [...snapshot];
        while (list.length < 2000) {
          const page = await api.runEvents(run.id, {offset: list.length, limit: 200});
          if (!valid) return;
          total = page.total;
          list.push(...page.items);
          if (!page.items.length || list.length >= total) break;
        }
        const page = await api.toolInvocations({run_id: run.id, limit: 200});
        if (valid) {
          if (!snapshot.length) seek(Math.max(0, list.length - 1));
          snapshot = list;
          setEvents(list);
          setError("");
          setCalls([...page.items].sort((a, b) => Date.parse(a.started_at) - Date.parse(b.started_at)));
          setTruncated(
            list.length < total ||
              (list.length >= 2000 && run.status === "running") ||
              page.total > page.items.length,
          );
        }
      } catch (e) {
        if (valid) setError(String(e));
      } finally {
        if (valid) {
          setLoading(false);
          if (run.status === "running") timer = setTimeout(update, 5000);
        }
      }
    }
    void update();
    return () => {
      valid = false;
      clearTimeout(timer);
    };
  }, [run.id, run.status, revision]);
  useEffect(() => {
    if (!playing) return;
    if (index >= events.length - 1) {
      play(false);
      return;
    }
    const timer = setTimeout(() => seek((i) => i + 1), 850);
    return () => clearTimeout(timer);
  }, [index, playing, events.length]);
  const event = events[index];
  const report = reviewFailure(run, calls, en);
  const files = events.filter((e) => e.type === "artifact.validation");
  const checks = events.filter((e) => e.type === "task.validation");
  const changes = events.filter((e) => e.type === "task.replan").length;
  const reflections = events.filter((e) => e.type === "task.reflection").length;
  const failed = run.status === "failed" || report.failures > 0;
  return (
    <>
      <div className="chat-tools-nav">
        <strong>
          {en ? "Trace" : "执行轨迹"} · {run.status}
        </strong>
        <Button size="small" disabled={loading} onClick={() => refresh((n) => n + 1)}>
          {en ? "Reload" : "刷新记录"}
        </Button>
      </div>
      {error && <small role="alert">{error}</small>}
      {loading ? (
        <small>{en ? "Loading…" : "加载中…"}</small>
      ) : (
        <>
          <RunDelivery run={run} events={events} calls={calls} truncated={truncated} />
          {truncated && <small>{en ? "Partial history" : "记录较多，仅展示部分轨迹和工具调用。"}</small>}
          {(files.length > 0 || checks.length > 0 || changes > 0 || reflections > 0) && (
            <section className="chat-tools-row">
              <strong>{en ? "Execution review" : "执行复核"}</strong>
              <p>
                {en ? "Replans requested" : "请求重规划"} {changes} ·{" "}
                {en ? "Claims challenged" : "成功声明复核"} {reflections}
              </p>
              {checks.length > 0 && (
                <p>
                  {en ? "Tool checks passed" : "工具检查通过"}{" "}
                  {checks.filter((e) => e.payload.passed === true).length}/{checks.length}
                </p>
              )}
              {files.length > 0 && (
                <p>
                  {en ? "File integrity verified" : "文件完整性通过"}{" "}
                  {files.filter((e) => e.payload.status === "verified").length}/
                  {files.filter((e) => e.payload.status !== "partial").length}
                </p>
              )}
              {files
                .filter((e) => e.payload.status !== "verified")
                .map((e) => (
                  <small key={e.id}>
                    {String(e.payload.artifact_id ?? "")} · {String(e.payload.status)}{" "}
                  </small>
                ))}
            </section>
          )}
          {failed && (
            <section className="chat-tools-row">
              <strong>{en ? "Failure review" : "失败复盘"}</strong>
              <p>
                {run.error_code} {run.error_message}
              </p>
              <p>
                {en ? "Successful calls" : "工具成功"} {report.successes} · {en ? "Failed" : "失败"}{" "}
                {report.failures}
              </p>
              {report.last && (
                <p>
                  {report.last.tool_name} · {report.last.error_code} {report.last.error_message}
                </p>
              )}
              <p>{report.advice}</p>
            </section>
          )}
          {event ? (
            <section className="chat-tools-row">
              <RunObservability
                key={run.id}
                events={events}
                en={en}
                truncated={truncated}
                jump={(i) => {
                  play(false);
                  seek(i);
                }}
              />
              <RunSnapshots
                run={run}
                events={events}
                index={index}
                jump={(i) => {
                  play(false);
                  seek(i);
                }}
              />
              <small>
                {index + 1} / {events.length} · {new Date(event.created_at).toLocaleTimeString()}
              </small>
              <p>
                #{event.seq} {event.type}
              </p>
              <div className="chat-tools-nav">
                <Button
                  size="small"
                  disabled={!index}
                  onClick={() => {
                    play(false);
                    seek(index - 1);
                  }}
                >
                  {en ? "Previous" : "上一步"}
                </Button>
                <Button
                  size="small"
                  disabled={events.length < 2}
                  onClick={() => {
                    if (index === events.length - 1) seek(0);
                    play(!playing);
                  }}
                >
                  {playing ? (en ? "Pause" : "暂停回放") : en ? "Play" : "回放"}
                </Button>
                <Button
                  size="small"
                  disabled={index === events.length - 1}
                  onClick={() => {
                    play(false);
                    seek(index + 1);
                  }}
                >
                  {en ? "Next" : "下一步"}
                </Button>
              </div>
              <Disclosure>
                <DisclosureSummary>{en ? "Event data" : "事件详情"}</DisclosureSummary>
                <pre className="run-data">{JSON.stringify(event.payload, null, 2)}</pre>
              </Disclosure>
            </section>
          ) : (
            <small>{en ? "No events" : "暂无事件"}</small>
          )}
          {calls.map((c) => (
            <Disclosure key={c.id}>
              <DisclosureSummary>
                {c.tool_name} · {c.status}{" "}
                {c.finished_at &&
                  ` · ${Math.max(0, Date.parse(c.finished_at) - Date.parse(c.started_at))} ms`}
              </DisclosureSummary>
              <pre className="run-data">
                {JSON.stringify({input: c.arguments, output: c.result, error: c.error_message}, null, 2)}
              </pre>
            </Disclosure>
          ))}
        </>
      )}
    </>
  );
}

export function RunCenter({
  conversation,
  navigate,
}: {
  conversation: Conversation;
  navigate: (id: string) => Promise<void>;
}) {
  const en = usePreferences().language === "en";
  const [items, setItems] = useState<Run[]>([]);
  const [selected, select] = useState("");
  const [error, setError] = useState("");
  const [active, setActive] = useState(false);
  const [allAgents, scope] = useState(false);
  const [offset, page] = useState(0);
  const [total, count] = useState(0);
  const [revision, refresh] = useState(0);
  const [enabled, enable] = useState(() => {
    try {
      return (
        localStorage.getItem(notificationsKey()) === "yes" &&
        typeof Notification !== "undefined" &&
        Notification.permission === "granted"
      );
    } catch {
      return false;
    }
  });
  const conversations = useChat((s) => s.conversations);
  const agent = conversation.agent_id;
  // biome-ignore lint/correctness/useExhaustiveDependencies: Manual refresh restarts polling immediately.
  useEffect(() => {
    let valid = true;
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        const result = await api.runs({
          ...(allAgents ? {} : {agent_id: agent}),
          offset,
          limit: 50,
          ...(active ? {status: "running"} : {}),
        });
        if (valid) {
          setItems(result.items);
          count(result.total);
          setError("");
        }
      } catch (e) {
        if (valid) setError(String(e));
      } finally {
        if (valid) timer = setTimeout(poll, 10000);
      }
    }
    void poll();
    return () => {
      valid = false;
      clearTimeout(timer);
    };
  }, [agent, active, revision, allAgents, offset]);
  async function toggle() {
    try {
      if (!enabled && (await Notification.requestPermission()) !== "granted") {
        setError(en ? "Notification permission unavailable" : "未获得系统通知权限");
        return;
      }
      localStorage.setItem(notificationsKey(), enabled ? "no" : "yes");
      enable(!enabled);
    } catch (e) {
      setError(String(e));
    }
  }
  const run = items.find((r) => r.id === selected);
  return (
    <>
      <div className="chat-tools-nav">
        <Button
          size="small"
          aria-pressed={allAgents}
          onClick={() => {
            scope(!allAgents);
            select("");
            page(0);
            setItems([]);
          }}
        >
          {allAgents ? "返回当前 Agent" : "全部 Agent"}
        </Button>
        <Button
          size="small"
          onClick={() => {
            setActive(!active);
            page(0);
            select("");
          }}
        >
          {active ? (en ? "Recent runs" : "最近任务") : en ? "Running only" : "只看运行中"}
        </Button>
        <Button size="small" onClick={() => refresh((n) => n + 1)}>
          {en ? "Refresh" : "刷新"}
        </Button>
        {typeof Notification !== "undefined" && (
          <Button size="small" onClick={() => void toggle()}>
            {enabled
              ? en
                ? "Disable desktop alerts"
                : "关闭桌面通知"
              : en
                ? "Enable desktop alerts"
                : "开启桌面通知"}
          </Button>
        )}
      </div>
      {error && <small role="alert">{error}</small>}
      {run ? (
        <>
          <Button onClick={() => select("")}>{en ? "Back to list" : "返回任务列表"}</Button>
          {run.conversation_id && run.conversation_id !== conversation.id && (
            <Button onClick={() => void navigate(run.conversation_id ?? "")}>
              {en ? "Open conversation" : "打开所属会话"}
            </Button>
          )}
          <Timeline key={run.id} run={run} en={en} />
        </>
      ) : (
        <>
          <div className="chat-tools-nav">
            <strong>
              {allAgents ? "全部 Agent" : "当前 Agent"} · {total} 次运行
            </strong>
            <Button size="small" disabled={!offset} onClick={() => page(Math.max(0, offset - 50))}>
              上一页
            </Button>
            <Button size="small" disabled={offset + 50 >= total} onClick={() => page(offset + 50)}>
              下一页
            </Button>
          </div>
          {!active && <RunDiff key={allAgents ? "all" : agent} items={items} en={en} />}
          {!items.length && <small>{en ? "No runs" : "暂无任务"}</small>}
          {items.map((r) => (
            <div key={r.id} className="chat-tools-row">
              <Button type="link" onClick={() => select(r.id)}>
                {(
                  conversations.find((c) => c.id === r.conversation_id)?.title ??
                  r.conversation_id ??
                  r.id
                ).slice(0, 35)}
              </Button>
              <p>
                {r.status} · {new Date(r.started_at).toLocaleString()} · {r.tool_calls}{" "}
                {en ? "calls" : "次工具调用"}
              </p>
              <small>
                {allAgents ? "Agent " + (r.agent_id ?? "系统") + " · " : ""}
                {r.model} · {r.iterations} 轮 ·{" "}
                {r.prompt_tokens != null && r.completion_tokens != null
                  ? r.prompt_tokens + r.completion_tokens + " Token"
                  : "用量待统计"}
              </small>
              {r.error_code && <small>{r.error_code}</small>}
            </div>
          ))}
        </>
      )}
    </>
  );
}
