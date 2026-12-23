import {Button, Drawer, Input} from "@prism/ui";
import {
  ArrowRightLeft,
  Bookmark,
  Brain,
  Columns2,
  FolderGit2,
  History,
  ListChecks,
  ListOrdered,
  ListTree,
  Quote,
  Search,
  ShieldCheck,
  SquareCheck,
} from "lucide-react";
import {useEffect, useState} from "react";
import {api, request, type SearchHit} from "../../api";
import {usePreferences} from "../../preferences/Preferences";
import {recoverCompletedRun, useChat} from "../../stores/chat";
import {useUi} from "../../stores/ui";
import type {Conversation, Run, ToolResultEntry} from "../../types";
import {
  deskFor,
  emptyDesk,
  enqueue,
  handoff,
  linkVersions,
  parseCriteria,
  patchDesk,
  takeNext,
  useTasks,
} from "./taskState";
import "./chat-tools.css";
import {RunCenter} from "./RunCenter";
import {ServerQueue} from "./TaskAutomation";
import {ConversationDesk} from "./ConversationDesk";
import {TaskLibrary} from "./TaskLibrary";
import {GoalDesk} from "./GoalDesk";
import {ModelCompare} from "./ModelCompare";
import {SavedMessages} from "./ChatShelf";
import {useAuth} from "../../stores/auth";
import {assessmentFor} from "./taskState";

export function RunWatch({runId}: {runId: string}) {
  const en = usePreferences().language === "en";
  const [status, setStatus] = useState("");
  useEffect(() => {
    let last = Date.now(),
      next = 0,
      alive = true,
      checking = false;
    const unsubscribe = useChat.subscribe((s, prev) => {
      if (
        s.streamText !== prev.streamText ||
        s.streamReasoning !== prev.streamReasoning ||
        s.streamLogs !== prev.streamLogs ||
        s.runProgress !== prev.runProgress ||
        s.streamTools !== prev.streamTools
      ) {
        last = Date.now();
        setStatus("");
      }
    });
    const timer = setInterval(async () => {
      if (checking || Date.now() - last < 60000 || Date.now() < next) return;
      checking = true;
      next = Date.now() + 30000;
      const mark = last;
      setStatus(en ? "Checking progress…" : "一分钟未收到进展，正在检查运行状态…");
      try {
        const run = await request<Run>(`/runs/${encodeURIComponent(runId)}`, {
          signal: AbortSignal.timeout(15000),
        });
        if (alive && mark === last && run.status === "succeeded" && (await recoverCompletedRun(runId)))
          return;
        if (alive && mark === last)
          setStatus(
            run.status === "running"
              ? Date.now() - last >= 180000
                ? en
                  ? "No progress for over three minutes. Check the running tool before stopping."
                  : "超过三分钟没有进展，任务可能卡住。请检查正在运行的工具，确认后再停止。"
                : en
                  ? "Still running. Waiting for output."
                  : "服务端仍在执行，暂未收到新输出。"
              : (en ? "Server status: " : "服务端状态为 ") + run.status,
          );
      } catch {
        if (alive && mark === last)
          setStatus(
            en ? "Could not confirm status. Check your connection." : "无法确认运行状态，请检查连接。",
          );
      } finally {
        checking = false;
      }
    }, 5000);
    return () => {
      alive = false;
      unsubscribe();
      clearInterval(timer);
    };
  }, [runId, en]);
  return status ? (
    <div role="status" className="run-watch">
      {status}{" "}
      <Button size="small" onClick={() => void useChat.getState().stop()}>
        {en ? "Stop" : "停止任务"}
      </Button>
    </div>
  ) : null;
}

function QuoteSelection({id, en}: {id: string; en: boolean}) {
  const [picked, setPicked] = useState<{text: string; x: number; y: number} | null>(null);
  useEffect(() => {
    function read() {
      const sel = window.getSelection();
      if (!sel?.rangeCount || sel.isCollapsed) {
        setPicked(null);
        return;
      }
      const range = sel.getRangeAt(0);
      const node = range.commonAncestorContainer;
      const el = node instanceof Element ? node : node.parentElement;
      if (
        !el?.closest(".chat-message") ||
        el.closest("[data-chat-id]")?.getAttribute("data-chat-id") !== id
      ) {
        setPicked(null);
        return;
      }
      const rect = range.getBoundingClientRect?.() ?? el.getBoundingClientRect();
      setPicked({
        text: sel.toString().trim(),
        x: Math.max(8, Math.min(innerWidth - 132, rect.left)),
        y: Math.max(6, rect.top - 38),
      });
    }
    document.addEventListener("selectionchange", read);
    return () => document.removeEventListener("selectionchange", read);
  }, [id]);
  if (!picked?.text) return null;
  return (
    <div style={{position: "fixed", top: picked.y, left: picked.x, zIndex: 1200}}>
      <Button
        type="primary"
        size="small"
        icon={<Quote size={14} />}
        onMouseDown={(e) => e.preventDefault()}
        onClick={() => {
          const state = useChat.getState();
          if (state.conversation?.id !== id) return;
          state.setInput(
            [
              state.input,
              `${picked.text
                .split("\n")
                .map((line) => `> ${line}`)
                .join("\n")}\n\n`,
            ]
              .filter(Boolean)
              .join("\n"),
          );
          window.getSelection()?.removeAllRanges();
          setPicked(null);
          document.querySelector<HTMLTextAreaElement>(".chat-workspace .composer textarea")?.focus();
        }}
      >
        {en ? "Quote" : "引用追问"}
      </Button>
    </div>
  );
}

type Page =
  | "desk"
  | "saved"
  | "compare"
  | "projects"
  | "library"
  | "runs"
  | "search"
  | "queue"
  | "handoff"
  | "criteria"
  | "versions"
  | "edit"
  | "correct";
export function ChatTools({
  conversation,
  tools,
  send,
}: {
  conversation: Conversation;
  tools: ToolResultEntry[];
  send: (text: string) => Promise<boolean>;
}) {
  const en = usePreferences().language === "en";
  const id = conversation.id;
  const owner = useAuth((s) => s.me?.key_id) ?? "";
  const desk = useTasks((s) => s.byId[id] ?? emptyDesk);
  const messages = useChat((s) => s.messages);
  const busy = useChat((s) => s.busy);
  const input = useChat((s) => s.input);
  const command = useChat((s) => s.slashRunning);
  const interrupted = useChat((s) => s.interruptedReply);
  const loading = useChat((s) => s.messagesLoading || s.messagesFailed);
  const [page, show] = useState<Page | null>(null);
  const [draft, setDraft] = useState("");
  const [queued, setQueued] = useState("");
  const [query, setQuery] = useState("");
  const [offset, setOffset] = useState(0);
  const [hits, setHits] = useState<SearchHit[] | null>(null);
  const [working, setWorking] = useState(false);
  const [error, setError] = useState("");
  const labels: Record<Page, string> = en
    ? {
        search: "Search",
        desk: "Messages & context",
        runs: "Runs",
        projects: "Projects & goals",
        saved: "Saved",
        compare: "Compare models",
        library: "Memory & workflows",
        queue: "Queue",
        handoff: "Handoff",
        criteria: "Acceptance",
        versions: "Versions",
        edit: "Edit and regenerate",
        correct: "Save correction",
      }
    : {
        search: "搜索",
        desk: "目录与上下文",
        runs: "任务",
        projects: "项目与目标",
        saved: "书签与收藏",
        compare: "模型对比",
        library: "记忆与工作流",
        queue: "队列",
        handoff: "交接",
        criteria: "验收",
        versions: "版本",
        edit: "编辑并重新生成",
        correct: "纠错学习",
      };
  const current = messages.find((m) => m.id === (desk.edit || desk.correction));
  const title = en ? "Conversation tools" : "对话工具";
  function close() {
    show(null);
    setError("");
    patchDesk(id, {edit: undefined, correction: undefined});
  }
  function openTab(key: Page) {
    patchDesk(id, {edit: undefined, correction: undefined});
    setError("");
    if (key === "handoff") setDraft(handoff(messages, tools, id, interrupted?.message));
    show(key);
  }
  useEffect(() => {
    if (desk.edit) {
      setDraft(current?.content ?? "");
      show("edit");
      setError("");
    }
    if (desk.correction) {
      setDraft("");
      show("correct");
      setError("");
    }
  }, [desk.edit, desk.correction, current?.content]);
  useEffect(() => {
    if (page !== "search") return;
    setHits(null);
    setError("");
    if (!query.trim()) return;
    let valid = true;
    const timer = setTimeout(() => {
      const params = new URLSearchParams({q: query.trim(), offset: String(offset)});
      request<SearchHit[]>(`/agents/${encodeURIComponent(conversation.agent_id)}/messages/search?${params}`)
        .then((items) => {
          if (valid) setHits(items);
        })
        .catch((e) => {
          if (valid) setError(String(e));
        });
    }, 250);
    return () => {
      valid = false;
      clearTimeout(timer);
    };
  }, [page, conversation.agent_id, query, offset]);
  async function perform(fn: () => Promise<void>) {
    if (working) return;
    setWorking(true);
    setError("");
    try {
      await fn();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setWorking(false);
    }
  }
  async function navigate(cid: string, mid?: string, across = false) {
    const target = await api.conversation(cid);
    if (across && target.agent_id !== conversation.agent_id) {
      const {useWorkspace} = await import("../../stores/workspace");
      if (useChat.getState().conversation?.id !== id) return;
      if (!useWorkspace.getState().agents.some((a) => a.id === target.agent_id))
        throw new Error("当前工作区不可切换到该 Agent");
      useWorkspace.getState().setActive(target.agent_id);
      await useChat.getState().load(target.agent_id, target);
      return;
    }
    if (useChat.getState().conversation?.id !== id || target.agent_id !== conversation.agent_id) return;
    if (cid !== id) await useChat.getState().open(target);
    const state = useChat.getState();
    if (state.conversation?.id !== cid || state.messagesFailed) return;
    if (mid) {
      if (state.messages.some((m) => m.id === mid)) patchDesk(cid, {locate: mid});
      else useUi.getState().setError(en ? "Message unavailable" : "消息已不存在");
    }
    if (cid === id) close();
  }
  async function branch(edit: boolean) {
    const first = edit ? desk.edit : messages[0]?.id;
    if (!first || !draft.trim() || busy || loading) return;
    const {conversation: target} = await request<{conversation: Conversation}>(
      `/conversations/${encodeURIComponent(id)}/fork?before=true`,
      {
        method: "POST",
        body: JSON.stringify({
          up_to_message_id: first,
          title: (edit
            ? draft.trim().split("\n")[0]
            : conversation.title + (en ? " (handoff)" : "（交接）")
          ).slice(0, 160),
        }),
      },
    );
    const state = useChat.getState();
    if (state.conversation?.id !== id || state.busy || target.agent_id !== conversation.agent_id) return;
    useChat.setState({conversations: [target, ...state.conversations.filter((c) => c.id !== target.id)]});
    if (edit) linkVersions(conversation, target);
    close();
    await state.open(target);
    const fresh = useChat.getState();
    if (fresh.conversation?.id !== target.id || fresh.busy || fresh.messagesFailed) return;
    fresh.setInput(draft);
    if (edit && !current?.attachments?.length) {
      fresh.setInput("");
      const ok = await send(draft);
      const now = useChat.getState();
      if (!ok && now.conversation?.id === target.id && !now.input && !now.interruptedReply)
        now.setInput(draft);
    }
  }
  async function correct() {
    if (!draft.trim()) return;
    await request("/memories", {
      method: "POST",
      body: JSON.stringify({
        agent_id: conversation.agent_id,
        source_conversation_id: id,
        sensitivity: conversation.sensitivity,
        tags: ["correction"],
        content: draft.trim(),
      }),
    });
    close();
    useUi.getState().setNotice(en ? "Correction saved to agent memory" : "纠正内容已保存到当前 Agent 记忆");
  }
  const key = page ?? "search";
  const edit = page === "edit";
  const queue = desk.queue;
  const criteria = desk.criteria;
  const summary = criteria.filter((c) => c.passed).length;
  const assessments = page === "criteria" ? assessmentFor(messages, criteria) : new Map<number, string>();
  return (
    <>
      <QuoteSelection id={id} en={en} />
      <Button
        size="small"
        type="text"
        title={title}
        aria-label={title}
        icon={<ListChecks size={17} />}
        onClick={() => openTab(queue.length ? "queue" : "search")}
      >
        {queue.length || null}
      </Button>
      <Drawer
        width={page === "compare" ? "min(1240px, 98vw)" : undefined}
        title={title}
        placement="right"
        open={!!page}
        onClose={() => {
          if (!working) close();
        }}
      >
        <div className="chat-tools">
          <nav className="chat-tool-picker" aria-label={title}>
            {(
              [
                ["search", Search],
                ["desk", ListTree],
                ["saved", Bookmark],
                ["compare", Columns2],
                ["runs", SquareCheck],
                ["projects", FolderGit2],
                ["library", Brain],
                ["queue", ListOrdered],
                ["handoff", ArrowRightLeft],
                ["criteria", ShieldCheck],
                ["versions", History],
              ] as const
            ).map(([p, Icon]) => (
              <Button
                key={p}
                size="small"
                type="text"
                aria-pressed={page === p}
                className="chat-tool-choice"
                icon={<Icon size={15} aria-hidden="true" />}
                disabled={working}
                onClick={() => openTab(p)}
              >
                {labels[p]}
                {p === "queue" && queue.length ? ` (${queue.length})` : ""}
              </Button>
            ))}
          </nav>
          {error && <div role="alert">{error}</div>}
          {desk.storageFailed && (
            <small role="alert">
              {en
                ? "Browser storage unavailable. Changes are temporary."
                : "浏览器存储不可用，当前更改仅临时保留。"}
            </small>
          )}
          {page === "library" && <TaskLibrary key={id} conversation={conversation} en={en} />}
          {page === "desk" && <ConversationDesk key={id} chat={conversation} close={close} owner={owner} />}
          {page === "saved" && (
            <SavedMessages
              agent={conversation.agent_id}
              navigate={(cid, mid) => void perform(() => navigate(cid, mid))}
            />
          )}
          {page === "compare" && (
            <ModelCompare
              key={id}
              chat={conversation}
              owner={owner}
              navigate={(cid) => void perform(() => navigate(cid))}
            />
          )}
          {page === "projects" && (
            <GoalDesk
              key={JSON.stringify([owner, id])}
              conversation={conversation}
              owner={owner}
              navigate={(cid) => perform(() => navigate(cid))}
            />
          )}
          {page === "runs" && (
            <RunCenter
              conversation={conversation}
              navigate={(cid) => perform(() => navigate(cid, undefined, true))}
            />
          )}
          {page === "search" && (
            <>
              <Button
                size="small"
                onClick={() => {
                  close();
                  patchDesk(id, {findQuery: query.trim()});
                }}
              >
                {en ? "Find in this conversation" : "查找当前对话"} · Ctrl / ⌘ F
              </Button>
              <Input
                aria-label={labels.search}
                placeholder={en ? "Search this agent’s conversations" : "搜索当前 Agent 的所有会话正文"}
                maxLength={100}
                value={query}
                onChange={(e) => {
                  setQuery(e.target.value);
                  setOffset(0);
                }}
              />
              {query.trim() && !error && !hits && <small>{en ? "Searching…" : "搜索中…"}</small>}
              {hits?.length === 0 && <small>{en ? "No matches" : "没有匹配的消息"}</small>}
              {hits?.map((h) => {
                const cid = h.conversation_id;
                if (!cid) return null;
                const at = h.excerpt.toLowerCase().indexOf(query.trim().toLowerCase());
                const end = at + query.trim().length;
                return (
                  <div key={h.id} className="chat-tools-row">
                    <Button
                      type="link"
                      disabled={working}
                      onClick={() => void perform(() => navigate(cid, h.id))}
                    >
                      {h.title.slice(0, 36)}
                    </Button>
                    <div>
                      {at < 0 ? (
                        h.excerpt
                      ) : (
                        <>
                          {h.excerpt.slice(0, at)}
                          <mark>{h.excerpt.slice(at, end)}</mark>
                          {h.excerpt.slice(end)}
                        </>
                      )}
                    </div>
                  </div>
                );
              })}
              <div>
                {offset > 0 && (
                  <Button onClick={() => setOffset(offset - 25)}>{en ? "Previous" : "上一页"}</Button>
                )}
                {hits?.length === 25 && (
                  <Button onClick={() => setOffset(offset + 25)}>{en ? "Next" : "下一页"}</Button>
                )}
              </div>
            </>
          )}
          {page === "queue" && (
            <>
              <ServerQueue key={id} id={id} busy={busy || loading || !!command} />
              <strong>本机队列</strong>
              <small>
                {en
                  ? "Text tasks run in order after success. Saved in this browser. Reloads, switching away, interruptions and approvals pause the queue."
                  : "文本任务成功后依次发送，队列保存在本机浏览器。刷新、切换会话、审批或中断后暂停，需手动恢复。"}
              </small>
              <Input.TextArea
                rows={3}
                aria-label={labels.queue}
                value={queued}
                onChange={(e) => setQueued(e.target.value)}
                placeholder={en ? "Next task" : "下一项任务"}
              />
              <Button
                disabled={!queued.trim() || queue.length >= 20}
                onClick={() => {
                  if (enqueue(id, queued, busy && !command)) setQueued("");
                }}
              >
                {en ? "Add to queue" : "加入队列"}
              </Button>
              {queue.length > 0 && (
                <Button
                  disabled={loading || !!command}
                  onClick={() => {
                    if (busy) patchDesk(id, {paused: !desk.paused});
                    else {
                      const value = takeNext(id, true);
                      if (value)
                        void send(value).then((ok) => {
                          if (
                            !ok &&
                            useChat.getState().conversation?.id === id &&
                            !useChat.getState().interruptedReply
                          ) {
                            setQueued(value);
                            patchDesk(id, {paused: true});
                          }
                        });
                    }
                  }}
                >
                  {busy
                    ? desk.paused
                      ? en
                        ? "Resume"
                        : "恢复队列"
                      : en
                        ? "Pause"
                        : "暂停队列"
                    : en
                      ? "Run queue"
                      : "开始执行队列"}
                </Button>
              )}
              {queue.map((task, i) => (
                <div className="chat-tools-row" key={task.id}>
                  <p>
                    {i + 1}. {task.text}
                  </p>
                  {[-1, 1].map((step) => (
                    <Button
                      key={step}
                      size="small"
                      disabled={!queue[i + step]}
                      onClick={() => {
                        const items = [...queue];
                        items.splice(i, 1);
                        items.splice(i + step, 0, task);
                        patchDesk(id, {queue: items});
                      }}
                    >
                      {step < 0 ? (en ? "Up" : "上移") : en ? "Down" : "下移"}
                    </Button>
                  ))}
                  <Button
                    size="small"
                    type="text"
                    onClick={() => patchDesk(id, {queue: queue.filter((t) => t.id !== task.id)})}
                  >
                    {en ? "Cancel" : "取消"}
                  </Button>
                </div>
              ))}
            </>
          )}
          {(edit || page === "handoff") && (
            <>
              <strong>{labels[key]}</strong>
              <small>
                {edit
                  ? current?.attachments?.length
                    ? en
                      ? "Reattach files in the new draft before sending."
                      : "原问题含附件，请在新分支中重新添加附件后发送。"
                    : en
                      ? "A new branch preserves the original reply. Tools may run again."
                      : "原回答保留在旧版本，新分支会重新请求并可能再次执行工具。"
                  : en
                    ? "Review the extract before continuing in a new draft. Files are not copied."
                    : "请核对交接摘录。新会话保留模型和知识库设置，附件不会复制，草稿不会自动发送。"}
              </small>
              <Input.TextArea
                rows={13}
                aria-label={labels[key]}
                value={draft}
                disabled={working}
                onChange={(e) => setDraft(e.target.value)}
              />
              <Button
                type="primary"
                disabled={busy || loading || working || !messages.length || !draft.trim()}
                onClick={() => void perform(() => branch(edit))}
              >
                {edit && !current?.attachments?.length
                  ? en
                    ? "Regenerate in branch"
                    : "新分支重新生成"
                  : en
                    ? "Create draft"
                    : "创建新会话草稿"}
              </Button>
            </>
          )}
          {page === "correct" && (
            <>
              <strong>{labels.correct}</strong>
              <blockquote>{current?.content.slice(0, 300)}</blockquote>
              <small>
                {en
                  ? "Save only the correction below for future conversations with this agent."
                  : "仅将下方正确内容存入当前 Agent 的长期记忆，供后续对话检索。"}
              </small>
              <Input.TextArea
                aria-label={labels.correct}
                rows={5}
                maxLength={1000}
                value={draft}
                onChange={(e) => setDraft(e.target.value)}
                disabled={working}
              />
              <Button
                type="primary"
                disabled={!draft.trim() || working}
                onClick={() => void perform(correct)}
              >
                {en ? "Save correction" : "确认保存纠正"}
              </Button>
            </>
          )}
          {page === "versions" && (
            <>
              <small>
                {en
                  ? "Branch links are saved in this browser. Versions remain separate conversations."
                  : "版本关联保存在本机浏览器。每个版本均保留为独立会话。"}
              </small>
              {(desk.versions.length ? desk.versions : [conversation]).map((v, i) => (
                <Button
                  key={v.id}
                  disabled={working || v.id === id}
                  onClick={() => void perform(() => navigate(v.id))}
                >
                  V{i + 1} · {v.title.slice(0, 28)}
                </Button>
              ))}
            </>
          )}
          {page === "criteria" && (
            <>
              <strong>{en ? "Acceptance criteria for the next message" : "下一条消息的验收标准"}</strong>
              <small>
                {en
                  ? "The first 20 lines go with your next regular message. This browser saves your checklist."
                  : "每行一项，前 20 项会随下一条普通消息发送。草稿和勾选保存在本机浏览器。"}
              </small>
              <Input.TextArea
                aria-label={labels.criteria}
                rows={5}
                maxLength={3000}
                value={desk.criteriaDraft}
                onChange={(e) => patchDesk(id, {criteriaDraft: e.target.value})}
              />
              <small>{parseCriteria(desk.criteriaDraft).length} / 20</small>
              {!desk.criteriaDraft && input.trim() && (
                <Button
                  onClick={() => {
                    const items = parseCriteria(input.split(/[。；;\n]/).join("\n")).map((c) => c.label);
                    patchDesk(id, {criteriaDraft: items.join("\n").slice(0, 3000)});
                  }}
                >
                  {en ? "Use requirements from draft" : "从输入框提取要求"}
                </Button>
              )}
              <Button onClick={() => patchDesk(id, {criteriaDraft: ""})}>
                {en ? "Clear draft" : "清空待发送标准"}
              </Button>
              {criteria.length > 0 && (
                <strong>
                  {en ? "User confirmed" : "人工确认"} {summary} / {criteria.length}
                </strong>
              )}
              {criteria.map((c, i) => (
                <div className="chat-tools-row" key={c.label}>
                  <div>
                    {c.label}
                    {assessments.has(i) && (
                      <div>
                        <small>
                          {en ? "Model report" : "模型自评"} · {assessments.get(i)}
                        </small>
                      </div>
                    )}
                  </div>
                  <Button
                    size="small"
                    aria-pressed={c.passed}
                    onClick={() =>
                      patchDesk(id, {
                        criteria: deskFor(id).criteria.map((t, j) =>
                          j === i ? {...t, passed: !t.passed} : t,
                        ),
                      })
                    }
                  >
                    {c.passed ? (en ? "Confirmed" : "已确认") : en ? "Confirm" : "确认通过"}
                  </Button>
                </div>
              ))}
            </>
          )}
        </div>
      </Drawer>
    </>
  );
}
