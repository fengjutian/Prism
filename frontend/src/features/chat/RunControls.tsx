import {Button, Disclosure, DisclosureSummary, Input} from "@prism/ui";
import {useState} from "react";
import {request} from "../../api";
import {usePreferences} from "../../preferences/Preferences";
import {useChat} from "../../stores/chat";
import type {ToolResultEntry} from "../../types";
import {ToolResultView} from "./messages/toolRenderers";

export function RunControls({id, tools}: {id: string; tools: ToolResultEntry[]}) {
  const {language} = usePreferences();
  const en = language === "en";
  const active = useChat((s) => s.activeRun);
  const run = active?.conversationId === id ? active.id : null;
  const stopping = useChat((s) => s.stopping);
  const turn = useChat((s) => s.runProgress?.turn);
  const [text, setText] = useState("");
  const [editing, edit] = useState(false);
  const [sending, setSending] = useState(false);
  const [notice, setNotice] = useState("");
  const plan = tools
    .slice()
    .reverse()
    .find((entry) => entry.tool === "write_todos" && entry.status === "succeeded");
  const loop = tools.some((entry) => entry.errorCode === "repeated_failure");
  const todos = (plan?.result as {todos?: {status: string}[]} | null)?.todos;
  const total = Array.isArray(todos) ? todos.length : 0;
  const completed = Array.isArray(todos) ? todos.filter((t) => t?.status === "completed").length : 0;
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
    <section
      style={{
        flex: "none",
        maxHeight: "30vh",
        overflowY: "auto",
        padding: "6px 16px",
        display: "grid",
        gap: 6,
      }}
    >
      {(run || total > 0) && (
        <div role="status">
          {run && (
            <small>
              {en ? "Turn " : "执行轮次 "}
              {turn || 1} · {en ? "Tool results " : "工具结果 "}
              {tools.length}
            </small>
          )}
          {total > 0 && (
            <div>
              <strong>
                {en ? "Plan progress " : "计划进度 "}
                {completed}/{total} · {Math.round((completed * 100) / total)}%
              </strong>
              <div style={{background: "var(--border, #ddd)", height: 4, borderRadius: 4}}>
                <div
                  style={{
                    background: "var(--primary, #23876c)",
                    height: 4,
                    width: `${(100 * completed) / total}%`,
                  }}
                />
              </div>
            </div>
          )}
          {last && (
            <small>
              {en ? "Last check" : "最近一次检查"} ·{" "}
              {verified ? (en ? "Passed" : "通过") : en ? "Unverified" : "未通过或待确认"}
            </small>
          )}
        </div>
      )}
      {plan && (
        <Disclosure open={!!run}>
          <DisclosureSummary>{en ? "Task plan" : "任务计划"}</DisclosureSummary>
          <ToolResultView tool={plan.tool} status={plan.status} result={plan.result} />
        </Disclosure>
      )}
      {loop && (
        <small role="status">
          {en ? "Repeated failed calls were blocked." : "已拦截连续失败的相同工具调用。"}
        </small>
      )}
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
