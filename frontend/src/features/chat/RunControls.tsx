import {Button, Input, FilePicker, Select, Disclosure, DisclosureSummary} from "@prism/ui";
import {ChevronDown, ChevronUp} from "lucide-react";
import {type ReactNode, useState, useRef, useLayoutEffect} from "react";
import {request, api} from "../../api";
import {usePreferences} from "../../preferences/Preferences";
import {useChat} from "../../stores/chat";
import {enqueue} from "./taskState";
import {PlanEditor, phaseName} from "./TaskAutomation";
import type {ToolResultEntry} from "../../types";
import {readTodos, ToolResultView} from "./messages/toolRenderers";
import {planInstruction, sameResults} from "./conversationHelpers";

export function RunControls({id, tools, pause}: {id: string; tools: ToolResultEntry[]; pause?: ReactNode}) {
  const {language} = usePreferences();
  const en = language === "en";
  const active = useChat((s) => s.activeRun);
  const run = active?.conversationId === id ? active.id : null;
  const stopping = useChat((s) => s.stopping);
  const turn = useChat((s) => s.runProgress?.turn);
  const phase = useChat((s) => phaseName(s.runProgress));
  const [text, setText] = useState("");
  const [models, list] = useState<string[]>([]);
  const [model, switchTo] = useState("");
  const [goal, replaceGoal] = useState(false);
  const [file, attach] = useState<File>();
  const [trace, inspect] = useState<number>();
  const [expanded, setExpanded] = useState(false);
  const [side, sidebar] = useState(false);
  const [editing, edit] = useState(false);
  const [sending, setSending] = useState(false);
  const [notice, setNotice] = useState("");
  const lastRun = useRef(run);
  useLayoutEffect(() => {
    if (lastRun.current !== run) {
      lastRun.current = run;
      attach(undefined);
      replaceGoal(false);
      switchTo("");
      inspect(undefined);
    }
  }, [run]);
  const plan = tools
    .slice()
    .reverse()
    .find((entry) => entry.tool === "write_todos" && entry.status === "succeeded");
  const loop = tools.some((entry) => entry.errorCode === "repeated_failure");
  const repeated = !loop && sameResults(tools);
  const [from, choose] = useState(0);
  const todos = readTodos(plan?.result) ?? [];
  const total = todos.length;
  const completed = todos.filter((t) => t.status === "completed").length;
  const percent = total ? Math.round((100 * completed) / total) : 0;
  const current = todos.find((t) => t.status === "in_progress");
  const focus = current ?? todos.find((t) => t.status !== "completed");
  const step = focus ? todos.indexOf(focus) : -1;
  const done = total > 0 && total === completed;
  const canSubmit = !!text.trim() || (!goal && (!!file || !!model));
  const records = new Map<string, ToolResultEntry[]>();
  let currentStep = "";
  for (const entry of tools) {
    if (entry.tool === "write_todos") {
      const list = readTodos(entry.result) ?? [];
      currentStep =
        (list.find((t) => t.status === "in_progress") ?? list.find((t) => t.status !== "completed"))
          ?.content ?? "";
    } else if (currentStep) {
      const group = records.get(currentStep) ?? [];
      group.push(entry);
      records.set(currentStep, group);
    }
  }
  const details = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const box = details.current;
    if (!expanded || !box || step < 0) return;
    const row = box.querySelectorAll<HTMLElement>(".tool-todo")[step];
    if (row) box.scrollTop = Math.max(0, row.offsetTop - (box.clientHeight - row.offsetHeight) / 2);
  }, [expanded, step]);
  const checks = tools.filter((t) =>
    ["workspace.smoke_test", "workspace.compare_layout", "workspace.compare_interaction"].includes(t.tool),
  );
  const last = checks.at(-1);
  const result = last?.result as {ok?: boolean; matched?: boolean} | undefined;
  const verified = last?.status === "succeeded" && (result?.ok === true || result?.matched === true);
  if (!run && !editing && !plan && !loop && !repeated) return null;
  async function submit() {
    if (!run || !canSubmit || sending || stopping) return;
    setSending(true);
    setNotice("");
    try {
      let document = "";
      if (file) {
        if (file.size > 31000) throw new Error("请追加 31 KB 以内的 UTF-8 文本文件");
        document =
          file.name + "\n" + new TextDecoder("utf-8", {fatal: true}).decode(await file.arrayBuffer());
        if (document.includes("\0")) throw new Error("不支持二进制文件");
      }
      await request<void>(`/conversations/${encodeURIComponent(id)}/runs/${encodeURIComponent(run)}/steer`, {
        method: "POST",
        body: JSON.stringify({
          text: text.trim() || (file ? "请结合追加文件继续" : "请使用所选模型继续"),
          model: model || undefined,
          goal: goal || undefined,
          document: document || undefined,
        }),
      });
      setText("");
      attach(undefined);
      switchTo("");
      replaceGoal(false);
      edit(false);
      setNotice(en ? "Received for the next turn." : "已接收，将按补充要求继续。");
    } catch (error) {
      setNotice(
        error instanceof Error
          ? error.message
          : en
            ? "Delivery not confirmed. Draft retained."
            : "未确认送达，草稿已保留。",
      );
    } finally {
      setSending(false);
    }
  }
  return (
    <section className="chat-run-controls">
      {total > 0 && !done && (
        <div className="compact-progress" aria-hidden="true">
          <div style={{width: percent + "%"}} />
        </div>
      )}
      <div className="chat-run-line">
        {(run || plan) && (
          <div className="chat-run-stats">
            {run && (
              <span className="chat-status-chip" role="status" title={phase}>
                {stopping ? "停止中" : phase}
              </span>
            )}
            {run && !total && (
              <small>
                {en ? "Turn " : "执行轮次 "}
                {turn || 1} · {en ? "Tool results " : "工具结果 "}
                {tools.length}
              </small>
            )}
            {total > 0 && (
              <div className="chat-run-plan" style={done && !expanded ? {display: "none"} : undefined}>
                <strong>
                  {en ? "Task plan" : "任务计划"} {completed}/{total}
                </strong>
                <div className="chat-run-meter" aria-hidden="true">
                  <div style={{width: `${percent}%`}} />
                </div>
                <small>{percent}%</small>
                <span
                  className="chat-run-focus"
                  style={{whiteSpace: "nowrap"}}
                  title={focus?.content}
                  role="status"
                >
                  {focus ? (
                    <>
                      <b>
                        {current && run
                          ? en
                            ? "Current"
                            : "当前"
                          : current
                            ? en
                              ? "Unfinished"
                              : "未完成"
                            : en
                              ? "Next"
                              : "待办"}
                      </b>
                      {focus.content}
                    </>
                  ) : en ? (
                    "All steps completed"
                  ) : (
                    "全部步骤已完成"
                  )}
                </span>
              </div>
            )}
            {plan && (
              <Button
                size="small"
                type="text"
                aria-expanded={expanded}
                icon={expanded ? <ChevronUp size={15} /> : <ChevronDown size={15} />}
                onClick={() => setExpanded((value) => !value)}
              >
                {expanded
                  ? en
                    ? "Collapse plan"
                    : "收起计划"
                  : done
                    ? "查看已完成计划"
                    : en
                      ? "Expand plan"
                      : "展开计划"}
              </Button>
            )}
            {plan && (
              <Button
                size="small"
                type="text"
                aria-pressed={side && expanded}
                onClick={() => {
                  sidebar(!(side && expanded));
                  setExpanded(true);
                }}
              >
                {side && expanded ? "转为内嵌" : "侧栏计划"}
              </Button>
            )}
            {last && (!total || expanded) && (
              <small>
                {en ? "Last check" : "最近一次检查"} ·{" "}
                {verified ? (en ? "Passed" : "通过") : en ? "Unverified" : "未通过或待确认"}
              </small>
            )}
          </div>
        )}
        {run && pause}
        {run && !editing && (
          <Button
            size="small"
            disabled={stopping}
            onClick={() => {
              edit(true);
              void api
                .enabledModels()
                .then((x) => list(x.models))
                .catch(() => list([]));
              setNotice("");
            }}
          >
            {en ? "Add instructions" : "补充要求"}
          </Button>
        )}
      </div>
      {plan && expanded && (
        <div className={side ? "chat-run-details plan-sidebar" : "chat-run-details"} ref={details}>
          {side && (
            <Button size="small" onClick={() => setExpanded(false)}>
              收起侧栏
            </Button>
          )}
          {run && total > 0 && (
            <small>
              {en ? "Turn " : "执行轮次 "}
              {turn || 1} · {en ? "Tool results " : "工具结果 "}
              {tools.length}
            </small>
          )}
          <div hidden={done && !expanded}>
            <ToolResultView tool={plan.tool} status={plan.status} result={plan.result} />
          </div>
          {todos.map((t, i) => (
            <div key={i}>
              <Button
                size="small"
                type="text"
                aria-expanded={trace === i}
                onClick={() => inspect(trace === i ? undefined : i)}
              >
                步骤 {i + 1} · 执行记录（{records.get(t.content)?.length ?? 0}）
              </Button>
              {trace === i &&
                (records.get(t.content) ?? []).map((entry, j) => (
                  <Disclosure key={j}>
                    <DisclosureSummary>
                      {entry.tool} · {entry.status}
                    </DisclosureSummary>
                    <ToolResultView tool={entry.tool} status={entry.status} result={entry.result} />
                  </Disclosure>
                ))}
            </div>
          ))}
          {total > 0 && (
            <div className="smart-task">
              <PlanEditor
                disabled={sending || !!text}
                todos={todos}
                apply={(value) => {
                  setText(value);
                  edit(true);
                }}
              />
              <Button
                size="small"
                disabled={sending || completed === total || !!text}
                onClick={() => {
                  setText(planInstruction(todos, 0, false));
                  edit(true);
                }}
              >
                修改未完成计划
              </Button>
              <span>选择起点</span>
              {todos.map((_, i) => (
                <Button
                  size="small"
                  type={i === Math.min(from, total - 1) ? "primary" : "text"}
                  key={i}
                  title={todos[i].content}
                  aria-pressed={i === Math.min(from, total - 1)}
                  onClick={() => choose(i)}
                >
                  {i + 1}
                </Button>
              ))}
              <Button
                size="small"
                disabled={sending || !!text}
                onClick={() => {
                  setText(planInstruction(todos, Math.min(from, total - 1), true));
                  edit(true);
                }}
              >
                从第 {Math.min(from, total - 1) + 1} 步重新执行…
              </Button>
              <Button
                size="small"
                disabled={sending || !!text || todos[Math.min(from, total - 1)].status === "completed"}
                onClick={() => {
                  const index = Math.min(from, total - 1);
                  setText(
                    "请跳过第 " +
                      (index + 1) +
                      " 步「" +
                      todos[index].content +
                      "」，更新待办。先检查后续依赖，若无法安全跳过则暂停并说明，不得跳过审批或必要验证。",
                  );
                  edit(true);
                }}
              >
                跳过所选步骤…
              </Button>
            </div>
          )}
        </div>
      )}
      {repeated && (
        <small role="status">同一工具连续三次返回相同结果，可能未取得进展。请检查后暂停或补充要求。</small>
      )}
      {loop && (
        <small role="status">
          {en ? "Repeated failed calls were blocked." : "已拦截连续失败的相同工具调用。"}
        </small>
      )}
      {editing && (
        <>
          {run && (
            <div className="chat-tools-nav">
              <Button size="small" disabled={sending} aria-pressed={goal} onClick={() => replaceGoal(!goal)}>
                {goal ? "将替换最终目标 · 取消" : "改为替换最终目标"}
              </Button>
              <Select
                disabled={sending}
                value={model}
                options={[
                  {value: "", label: "保持当前模型"},
                  ...models.map((value) => ({value, label: value})),
                ]}
                onChange={switchTo}
              />
              <FilePicker disabled={sending} onFiles={(files) => attach(files[0])}>
                <Button size="small">追加文本文件（31 KB）</Button>
              </FilePicker>
              {file && (
                <Button size="small" onClick={() => attach(undefined)}>
                  移除 {file.name}
                </Button>
              )}
            </div>
          )}
          <Input.TextArea
            value={text}
            rows={text.includes("\n") ? 4 : 2}
            disabled={sending}
            maxLength={2000}
            aria-label={en ? "Additional instructions" : "补充要求内容"}
            placeholder={
              en ? "Applies next turn. Running tools will finish." : "下一轮生效，正在执行的工具会先完成。"
            }
            onChange={(e) => setText(e.target.value)}
          />
          {run && text.length > 2000 && <small>补充要求超过 2000 字，请缩短后提交。</small>}
          <div>
            {run && (
              <Button
                size="small"
                disabled={sending || stopping || !text.trim() || !!model || !!file || goal}
                onClick={() => {
                  if (!enqueue(id, text, true)) {
                    setNotice("队列已满，最多 20 条。");
                    return;
                  }
                  setText("");
                  edit(false);
                  setNotice("已加入发送队列，可在对话工具中管理。");
                }}
              >
                加入队列
              </Button>
            )}
            {!run && (
              <Button
                type="primary"
                size="small"
                disabled={sending || !text.trim()}
                onClick={async () => {
                  const state = useChat.getState();
                  if (state.busy || state.conversation?.id !== id) return;
                  setSending(true);
                  try {
                    if (await state.send([], {replayText: text.trim()})) {
                      setText("");
                      edit(false);
                    }
                  } finally {
                    setSending(false);
                  }
                }}
              >
                确认发送
              </Button>
            )}
            {run ? (
              <Button
                type="primary"
                size="small"
                disabled={!canSubmit || text.length > 2000 || sending || stopping}
                onClick={() => void submit()}
              >
                {sending
                  ? en
                    ? "Waiting for next turn…"
                    : "等待下一轮接收…"
                  : en
                    ? "Send instructions"
                    : "发送补充要求"}
              </Button>
            ) : (
              <Button
                size="small"
                disabled={sending || !text.trim()}
                onClick={() => {
                  const state = useChat.getState();
                  if (state.conversation?.id !== id) return;
                  state.setInput([state.input, text].filter(Boolean).join("\n"));
                  setText("");
                  edit(false);
                }}
              >
                {en ? "Move to composer" : "移到输入框"}
              </Button>
            )}
            <Button
              type="text"
              size="small"
              disabled={sending}
              onClick={() => {
                edit(false);
                setNotice("");
              }}
            >
              {en ? "Close" : "收起"}
            </Button>
          </div>
        </>
      )}
      {notice && <small role="status">{notice}</small>}
    </section>
  );
}
