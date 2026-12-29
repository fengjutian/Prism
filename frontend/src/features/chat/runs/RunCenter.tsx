import {Button, Disclosure, DisclosureSummary, Tag} from "@prism/ui";
import {useCallback, useEffect, useRef, useState} from "react";
import {api, request} from "../../../api";
import {usePreferences} from "../../../preferences/Preferences";
import {tr} from "../../../preferences/translator";
import {usePolling} from "../../../shared/usePolling";
import type {Conversation, Run, RunEvent, ToolInvocation} from "../../../types";
import {notificationsKey} from "../tasks/taskState";
import {RunSnapshots} from "./RunSnapshots";
import {RunDiff} from "./RunDiff";
import {RunObservability} from "../diagnostics/RunObservability";
import {RunDelivery} from "./RunDelivery";
import {useChat} from "../../../stores/chat";

type Gate = {state: "running" | "pausing" | "paused" | "recoverable"};
export function PauseControl({id, runId}: {id: string; runId: string}) {
  const {t} = usePreferences();
  const [gate, setGate] = useState<Gate["state"]>("running");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const path = `/conversations/${encodeURIComponent(id)}/runs/${encodeURIComponent(runId)}/pause`;
  const pollId = useRef(0);
  useEffect(() => {
    return () => {
      pollId.current += 1;
    };
  }, []);
  const check = useCallback(async () => {
    const current = ++pollId.current;
    try {
      const result = await request<Gate>(path);
      if (current === pollId.current) {
        setGate(result.state);
        setError("");
      }
    } catch {
      if (current === pollId.current && gate !== "running") setError(t("暂时无法确认暂停状态。"));
    }
  }, [path, gate, t]);
  usePolling(check, gate === "pausing" ? 1500 : 12000, !saving);
  async function toggle() {
    pollId.current += 1;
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
          (saving && gate === "recoverable" && t("正在从已保存的步骤恢复…")) ||
          (gate === "recoverable"
            ? t("执行进程已退出，可从已保存的工具结果继续。")
            : gate === "paused"
              ? t("已在服务端暂停，重启服务会丢失暂停现场。")
              : gate === "pausing"
                ? t("等待当前步骤结束后暂停…")
                : t("后台执行中"))}
      </small>
      <Button size="small" disabled={saving} onClick={() => void toggle()}>
        {gate === "recoverable"
          ? t("断点续跑")
          : gate === "running"
            ? t("暂停任务")
            : gate === "pausing"
              ? t("取消暂停")
              : t("继续任务")}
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
  const {t} = usePreferences();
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
          {t("可能用到的工具")} ·{" "}
          {failed
            ? t("暂时无法预检")
            : limited.length
              ? `${t("需留意")} ${limited.length}`
              : `${t("可用")} ${checks.length}`}
        </DisclosureSummary>
        {checks.map((c) => (
          <div key={c.name}>
            <Tag color={c.stage === "ready" ? "success" : "warning"}>{c.name}</Tag>{" "}
            {c.stage === "ready" ? t("可用") : c.reason}
          </div>
        ))}
        <small>{t("仅按草稿关键词预判，实际调用时仍需通过权限检查。")}</small>
      </Disclosure>
    </div>
  );
}

export function reviewFailure(run: Run, calls: ToolInvocation[]) {
  const failures = calls.filter((c) => ["error", "denied", "failed", "rejected"].includes(c.status));
  const last = failures.at(-1);
  const code = [run.error_code, run.error_message, last?.status, last?.error_code, last?.error_message].join(
    " ",
  );
  const advice = /denied|rejected|approval|permission|授权|权限/i.test(code)
    ? tr("核对工具绑定、权限与审批记录，授权前不要重试。")
    : /timeout|deadline|超时/i.test(code)
      ? tr("检查模型可用性与已保存结果，确认未完成部分后再继续。")
      : /quota|budget|limit|配额|超限/i.test(code)
        ? tr("检查预算或配额，拆分超出限制的任务。")
        : /not_found|no such file|不存在/i.test(code)
          ? tr("检查文件路径和工作目录是否正确。")
          : tr("查看最后事件，核实已经发生的写入，再决定如何继续。");
  return {
    last,
    advice,
    failures: failures.length,
    successes: calls.filter((c) => c.status === "succeeded").length,
  };
}

export function Timeline({run}: {run: Run}) {
  const {t} = usePreferences();
  const [events, setEvents] = useState<RunEvent[]>([]);
  const [calls, setCalls] = useState<ToolInvocation[]>([]);
  const [index, seek] = useState(0);
  const [playing, play] = useState(false);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [truncated, setTruncated] = useState(false);
  const [revision, refresh] = useState(0);
  const snapshot = useRef<RunEvent[]>([]);
  const generation = useRef(0);
  const pendingLoad = useRef(false);
  const refreshRef = useRef<() => Promise<void>>(async () => {});
  const loadTimeline = useCallback(async () => {
    pendingLoad.current = false;
    const current = generation.current;
    try {
      const list = [...snapshot.current];
      let total = 0;
      while (list.length < 2000) {
        const page = await api.runEvents(run.id, {offset: list.length, limit: 200});
        if (current !== generation.current) return;
        total = page.total;
        list.push(...page.items);
        if (!page.items.length || list.length >= total) break;
      }
      const page = await api.toolInvocations({run_id: run.id, limit: 200});
      if (current !== generation.current) return;
      if (!snapshot.current.length) seek(Math.max(0, list.length - 1));
      snapshot.current = list;
      setEvents(list);
      setError("");
      setCalls([...page.items].sort((a, b) => Date.parse(a.started_at) - Date.parse(b.started_at)));
      setTruncated(
        list.length < total ||
          (list.length >= 2000 && run.status === "running") ||
          page.total > page.items.length,
      );
    } catch (e) {
      if (current === generation.current) setError(String(e));
    } finally {
      if (current === generation.current) setLoading(false);
      if (pendingLoad.current) {
        pendingLoad.current = false;
        window.setTimeout(() => void refreshRef.current(), 0);
      }
    }
  }, [run.id, run.status]);
  const refreshTimeline = usePolling(loadTimeline, 5000, run.status === "running", false);
  refreshRef.current = refreshTimeline;
  // biome-ignore lint/correctness/useExhaustiveDependencies: reset the snapshot on status changes or manual refresh.
  useEffect(() => {
    generation.current += 1;
    snapshot.current = [];
    pendingLoad.current = true;
    setLoading(true);
    setError("");
    play(false);
    void refreshTimeline();
  }, [run.id, run.status, revision, refreshTimeline]);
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
  const report = reviewFailure(run, calls);
  const files = events.filter((e) => e.type === "artifact.validation");
  const checks = events.filter((e) => e.type === "task.validation");
  const changes = events.filter((e) => e.type === "task.replan").length;
  const reflections = events.filter((e) => e.type === "task.reflection").length;
  const failed = run.status === "failed" || report.failures > 0;
  return (
    <>
      <div className="chat-tools-nav">
        <strong>
          {t("执行轨迹")} · {run.status}
        </strong>
        <Button size="small" disabled={loading} onClick={() => refresh((n) => n + 1)}>
          {t("刷新记录")}
        </Button>
      </div>
      {error && <small role="alert">{error}</small>}
      {loading ? (
        <small>{t("加载中…")}</small>
      ) : (
        <>
          <RunDelivery run={run} events={events} calls={calls} truncated={truncated} />
          {truncated && <small>{t("记录较多，仅展示部分轨迹和工具调用。")}</small>}
          {(files.length > 0 || checks.length > 0 || changes > 0 || reflections > 0) && (
            <section className="chat-tools-row">
              <strong>{t("执行复核")}</strong>
              <p>
                {t("请求重规划")} {changes} · {t("成功声明复核")} {reflections}
              </p>
              {checks.length > 0 && (
                <p>
                  {t("工具检查通过")} {checks.filter((e) => e.payload.passed === true).length}/{checks.length}
                </p>
              )}
              {files.length > 0 && (
                <p>
                  {t("文件完整性通过")} {files.filter((e) => e.payload.status === "verified").length}/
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
            <section className="chat-tools-row run-trace-failure">
              <strong>{t("失败复盘")}</strong>
              {(run.error_code || run.error_message) && (
                <p>
                  {run.error_code} {run.error_message}
                </p>
              )}
              <p>
                {t("工具成功")} {report.successes} · {t("失败")} {report.failures}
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
                  {t("上一步")}
                </Button>
                <Button
                  size="small"
                  disabled={events.length < 2}
                  onClick={() => {
                    if (index === events.length - 1) seek(0);
                    play(!playing);
                  }}
                >
                  {playing ? t("暂停回放") : t("回放")}
                </Button>
                <Button
                  size="small"
                  disabled={index === events.length - 1}
                  onClick={() => {
                    play(false);
                    seek(index + 1);
                  }}
                >
                  {t("下一步")}
                </Button>
              </div>
              <Disclosure>
                <DisclosureSummary>{t("事件详情")}</DisclosureSummary>
                <pre className="run-data">{JSON.stringify(event.payload, null, 2)}</pre>
              </Disclosure>
            </section>
          ) : (
            <small>{t("暂无事件")}</small>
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
  const {t} = usePreferences();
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
  const loadRuns = useCallback(async () => {
    try {
      const result = await api.runs({
        ...(allAgents ? {} : {agent_id: agent}),
        offset,
        limit: 50,
        ...(active ? {status: "running"} : {}),
      });
      setItems(result.items);
      count(result.total);
      setError("");
    } catch (e) {
      setError(String(e));
    }
  }, [agent, active, allAgents, offset]);
  const refreshRuns = usePolling(loadRuns, 10000, true, false);
  // biome-ignore lint/correctness/useExhaustiveDependencies: trigger an immediate load when filters or pagination change.
  useEffect(() => {
    void refreshRuns();
  }, [agent, active, revision, allAgents, offset, refreshRuns]);
  async function toggle() {
    try {
      if (!enabled && (await Notification.requestPermission()) !== "granted") {
        setError(t("未获得系统通知权限"));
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
          {allAgents ? t("返回当前 Agent") : t("全部 Agent")}
        </Button>
        <Button
          size="small"
          onClick={() => {
            setActive(!active);
            page(0);
            select("");
          }}
        >
          {active ? t("最近任务") : t("只看运行中")}
        </Button>
        <Button size="small" onClick={() => refresh((n) => n + 1)}>
          {t("刷新")}
        </Button>
        {typeof Notification !== "undefined" && (
          <Button size="small" onClick={() => void toggle()}>
            {enabled ? t("关闭桌面通知") : t("开启桌面通知")}
          </Button>
        )}
      </div>
      {error && <small role="alert">{error}</small>}
      {run ? (
        <>
          <Button onClick={() => select("")}>{t("返回任务列表")}</Button>
          {run.conversation_id && run.conversation_id !== conversation.id && (
            <Button onClick={() => void navigate(run.conversation_id ?? "")}>{t("打开所属会话")}</Button>
          )}
          <Timeline key={run.id} run={run} />
        </>
      ) : (
        <>
          <div className="chat-tools-nav">
            <strong>
              {allAgents ? t("全部 Agent") : t("当前 Agent")} · {t("{0} 次运行", total)}
            </strong>
            <Button size="small" disabled={!offset} onClick={() => page(Math.max(0, offset - 50))}>
              {t("上一页")}
            </Button>
            <Button size="small" disabled={offset + 50 >= total} onClick={() => page(offset + 50)}>
              {t("下一页")}
            </Button>
          </div>
          {!active && <RunDiff key={allAgents ? "all" : agent} items={items} />}
          {!items.length && <small>{t("暂无任务")}</small>}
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
                {r.status} · {new Date(r.started_at).toLocaleString()} · {t("{0} 次工具调用", r.tool_calls)}
              </p>
              <small>
                {allAgents ? t("Agent {0} · ", r.agent_id ?? t("系统")) : ""}
                {r.model} · {t("{0} 轮", r.iterations)} ·{" "}
                {r.prompt_tokens != null && r.completion_tokens != null
                  ? r.prompt_tokens + r.completion_tokens + " Token"
                  : t("用量待统计")}
              </small>
              {r.error_code && <small>{r.error_code}</small>}
            </div>
          ))}
        </>
      )}
    </>
  );
}
