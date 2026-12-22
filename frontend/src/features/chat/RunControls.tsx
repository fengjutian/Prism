import {Button, Input} from "@prism/ui";
import {ChevronDown, ChevronUp} from "lucide-react";
import {type ReactNode, useState, useRef, useLayoutEffect} from "react";
import {request} from "../../api";
import {usePreferences} from "../../preferences/Preferences";
import {useChat} from "../../stores/chat";
import type {ToolResultEntry} from "../../types";
import {readTodos, ToolResultView} from "./messages/toolRenderers";

export function RunControls({id, tools, pause}: {id: string; tools: ToolResultEntry[]; pause?: ReactNode}) {
  const {language} = usePreferences();
  const en = language === "en";
  const active = useChat((s) => s.activeRun);
  const run = active?.conversationId === id ? active.id : null;
  const stopping = useChat((s) => s.stopping);
  const turn = useChat((s) => s.runProgress?.turn);
  const [text, setText] = useState("");
  const [expanded, setExpanded] = useState(false);
  const [editing, edit] = useState(false);
  const [sending, setSending] = useState(false);
  const [notice, setNotice] = useState("");
  const plan = tools
    .slice()
    .reverse()
    .find((entry) => entry.tool === "write_todos" && entry.status === "succeeded");
  const loop = tools.some((entry) => entry.errorCode === "repeated_failure");
  const todos = readTodos(plan?.result) ?? [];
  const total = todos.length;
  const completed = todos.filter((t) => t.status === "completed").length;
  const percent = total ? Math.round((100 * completed) / total) : 0;
  const current = todos.find((t) => t.status === "in_progress");
  const focus = current ?? todos.find((t) => t.status !== "completed");
  const step = focus ? todos.indexOf(focus) : -1;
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
  if (!run && !editing && !plan && !loop) return null;
  async function submit() {
    if (!run || !text.trim() || sending || stopping) return;
    setSending(true);
    setNotice("");
    try {
      await request<void>(`/conversations/${encodeURIComponent(id)}/runs/${encodeURIComponent(run)}/steer`, {
        method: "POST",
        body: JSON.stringify({text: text.trim()}),
      });
      setText("");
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
      <div className="chat-run-line">
        {(run || plan) && (
          <div className="chat-run-stats">
            {run && !total && (
              <small>
                {en ? "Turn " : "执行轮次 "}
                {turn || 1} · {en ? "Tool results " : "工具结果 "}
                {tools.length}
              </small>
            )}
            {total > 0 && (
              <div className="chat-run-plan">
                <strong>
                  {en ? "Task plan" : "任务计划"} {completed}/{total}
                </strong>
                <div className="chat-run-meter" aria-hidden="true">
                  <div style={{width: `${percent}%`}} />
                </div>
                <small>{percent}%</small>
                <span className="chat-run-focus" title={focus?.content} role="status">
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
                {expanded ? (en ? "Collapse plan" : "收起计划") : en ? "Expand plan" : "展开计划"}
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
              setNotice("");
            }}
          >
            {en ? "Add instructions" : "补充要求"}
          </Button>
        )}
      </div>
      {plan && expanded && (
        <div className="chat-run-details" ref={details}>
          {run && total > 0 && (
            <small>
              {en ? "Turn " : "执行轮次 "}
              {turn || 1} · {en ? "Tool results " : "工具结果 "}
              {tools.length}
            </small>
          )}
          <ToolResultView tool={plan.tool} status={plan.status} result={plan.result} />
        </div>
      )}
      {loop && (
        <small role="status">
          {en ? "Repeated failed calls were blocked." : "已拦截连续失败的相同工具调用。"}
        </small>
      )}
      {editing && (
        <>
          <Input.TextArea
            value={text}
            rows={2}
            disabled={sending}
            maxLength={2000}
            aria-label={en ? "Additional instructions" : "补充要求内容"}
            placeholder={
              en ? "Applies next turn. Running tools will finish." : "下一轮生效，正在执行的工具会先完成。"
            }
            onChange={(e) => setText(e.target.value)}
          />
          <div>
            {run ? (
              <Button
                type="primary"
                size="small"
                disabled={!text.trim() || sending || stopping}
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
