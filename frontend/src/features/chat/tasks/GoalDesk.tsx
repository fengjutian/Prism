import {Button, Disclosure, DisclosureSummary, Input, Popconfirm} from "@prism/ui";
import {useEffect, useRef, useState} from "react";
import {api} from "../../../api";
import {usePreferences} from "../../../preferences/Preferences";
import {usePolling} from "../../../shared/usePolling";
import {useChat} from "../../../stores/chat";
import type {Conversation, WorkflowExecutionDetail} from "../../../types";
import {
  assignProject,
  goalSpec,
  instructions,
  jobsKey,
  projects,
  skillDraft,
  type Job,
  type Mode,
} from "../workspace/projectState";

function Evidence({outputs}: {outputs: WorkflowExecutionDetail["node_outputs"]}) {
  const {t} = usePreferences();
  let queries = 0,
    reads = 0;
  for (const item of Object.values(outputs ?? {})) {
    const stats = item as {web_searches?: number; web_reads?: number};
    queries += stats?.web_searches ?? 0;
    reads += stats?.web_reads ?? 0;
  }
  return (
    <small>
      {t("已完成步骤 · web_search 成功 {0} 次 · web_fetch 成功 {1} 次。", queries, reads)}
      {reads
        ? t("工具调用记录不代表结论正确，请复查引用原文。")
        : t("未记录网页正文读取，不能确认已核对原文。")}
    </small>
  );
}

export function GoalDesk({
  conversation,
  owner,
  navigate,
}: {
  conversation: Conversation;
  owner: string;
  navigate: (id: string) => Promise<void>;
}) {
  const {t} = usePreferences();
  const {id, agent_id: agent} = conversation;
  const all = useChat((s) => s.conversations);
  const chat = useChat.getState();
  const [revision, refresh] = useState(0);
  const [notice, note] = useState("");
  const [busy, setBusy] = useState(false);
  const [mode, choose] = useState<Mode>("研究");
  const [execute, allow] = useState(false);
  const [goal, setGoal] = useState(
    () =>
      chat.input ||
      chat.messages
        .slice()
        .reverse()
        .find((m) => m.role === "user")?.content ||
      "",
  );
  const [steps, setSteps] = useState("");
  const [limit, setLimit] = useState(1);
  const storage = jobsKey(owner, id);
  const [jobs, setJobs] = useState<Job[]>(() => {
    try {
      const rows = JSON.parse(localStorage.getItem(storage) ?? "[]");
      return Array.isArray(rows)
        ? rows.filter(
            (j) =>
              typeof j?.id === "string" &&
              typeof j.goal === "string" &&
              Array.isArray(j.names) &&
              j.names.every((s: unknown) => typeof s === "string"),
          )
        : [];
    } catch {
      return [];
    }
  });
  const [selected, select] = useState(0);
  const job = jobs[selected];
  const [detail, setDetail] = useState<WorkflowExecutionDetail | null>(null);
  const [pollError, warn] = useState("");
  const [pollStopped, setPollStopped] = useState(false);
  const pollId = useRef(0);
  const [skill, edit] = useState<string | null>(null);
  let list: ReturnType<typeof projects> = [];
  let unavailable = !owner;
  try {
    list = projects(owner).filter((p) => p.agent === agent);
  } catch {
    unavailable = true;
  }
  const current = list.find((p) => p.members.includes(id));
  const [name, rename] = useState(current?.name ?? "");
  const [rules, configure] = useState(current?.rules ?? "");
  const [pending, setPending] = useState("");
  // biome-ignore lint/correctness/useExhaustiveDependencies: reset workflow detail after a manual replay or job switch.
  useEffect(() => {
    pollId.current += 1;
    setDetail(null);
    warn("");
    edit(null);
    setPollStopped(false);
  }, [job, revision]);
  const pollingActive = Boolean(job) && (!detail || ["pending", "running", "queued"].includes(detail.status));
  usePolling(
    async () => {
      if (!job) return;
      const current = ++pollId.current;
      try {
        const row = await api.workflowExecution(job.id);
        if (current !== pollId.current) return;
        setDetail(row);
        warn("");
      } catch (e) {
        if (current !== pollId.current) return;
        warn(String(e));
        setPollStopped(true);
      }
    },
    3500,
    pollingActive && !pollStopped,
  );
  async function perform(fn: () => Promise<void>) {
    if (busy) return;
    setBusy(true);
    note("");
    try {
      await fn();
    } catch (e) {
      note(String(e));
    } finally {
      setBusy(false);
    }
  }
  function toDraft(text: string) {
    const s = useChat.getState();
    if (s.conversation?.id !== id) return;
    s.setInput([s.input, text].filter(Boolean).join("\n\n"));
    note(t("已加入草稿，尚未发送"));
  }
  async function launch() {
    const packet = goalSpec(mode, agent, goal, steps, instructions(owner, agent, id), execute, limit);
    const title = mode + " · " + new Date().toLocaleString();
    const flow = await api.createWorkflowDefinition({
      name: title,
      enabled: true,
      spec: {name: title, ...packet.spec},
    });
    const run = await api.runWorkflow(flow.id, packet.input);
    const updated = [{id: run.id, mode, names: packet.names, goal}, ...jobs];
    allow(false);
    setJobs(updated);
    select(0);
    try {
      localStorage.setItem(storage, JSON.stringify(updated));
    } catch {
      note(t("任务已启动，本地索引保存失败。请记下执行 ID {0}", run.id));
    }
  }
  const active = detail?.id === job?.id ? detail : null;
  const done = active?.status === "succeeded";
  const output = job && (active?.node_outputs?.["s" + job.names.length] as {text?: string} | undefined);
  const verdict = output?.text?.match(/目标判定[：:]\s*(部分达标|达标|阻塞)/)?.[1];
  const suggestions = goal
    .split(/[\n；;]|然后|最后/)
    .map((s) => s.trim())
    .filter(Boolean);
  if (unavailable) return <small>{t("当前账号或浏览器存储不可用。")}</small>;
  return (
    <>
      <strong>{t("项目空间 · {0}", current?.name || t("未加入"))}</strong>
      <small>
        {t(
          "项目按账号和智能体在本机保存。项目要求随普通聊天消息及新后台任务发送。修改后对项目内所有会话生效。",
        )}
      </small>
      <div className="chat-tools-nav">
        {list.map((p) => (
          <Button
            key={p.name}
            size="small"
            onClick={() => {
              rename(p.name);
              configure(p.rules);
            }}
          >
            {p.name} ({p.members.length})
          </Button>
        ))}
      </div>
      <Input
        value={name}
        maxLength={60}
        placeholder={t("选择已有项目或输入新名称")}
        onChange={(e) => {
          rename(e.target.value);
          const p = list.find((p) => p.name === e.target.value.trim());
          if (p) configure(p.rules);
        }}
      />
      <Input.TextArea
        value={rules}
        rows={3}
        maxLength={3000}
        placeholder={t("项目指令，例如术语、交付格式、必须验证的内容")}
        onChange={(e) => configure(e.target.value)}
      />
      <div className="chat-tools-nav">
        <Button
          disabled={busy || !name.trim()}
          onClick={() =>
            void perform(async () => {
              assignProject(owner, agent, id, name, rules);
              note(t("项目要求已保存"));
            })
          }
        >
          {t("保存并加入项目")}
        </Button>
        {current && (
          <Button
            disabled={busy}
            onClick={() =>
              void perform(async () => {
                assignProject(owner, agent, id, "", "");
                rename("");
                configure("");
                note(t("已退出项目"));
              })
            }
          >
            {t("退出项目")}
          </Button>
        )}
      </div>
      {current &&
        all
          .filter((c) => current.members.includes(c.id) && c.id !== id)
          .map((c) => (
            <Button key={c.id} size="small" onClick={() => void navigate(c.id)}>
              {c.title}
            </Button>
          ))}
      <strong>{t("后台任务")}</strong>
      <div className="chat-tools-nav">
        {(["研究", "核查", "目标"] as const).map((m, i) => (
          <Button
            key={m}
            type={mode === m ? "primary" : "text"}
            disabled={busy}
            onClick={() => {
              choose(m);
              allow(false);
            }}
          >
            {[t("深度研究"), t("事实核查"), t("Goal 目标")][i]}
          </Button>
        ))}
      </div>
      <Input.TextArea
        rows={4}
        value={goal}
        maxLength={6000}
        onChange={(e) => setGoal(e.target.value)}
        placeholder={t("输入目标或待核查内容")}
      />
      {mode === "目标" && (
        <>
          <Button
            size="small"
            onClick={() =>
              setSteps(
                (suggestions.length > 1
                  ? suggestions.slice(0, 12)
                  : [
                      t("明确交付物和验收标准，列出执行计划"),
                      t("按原始目标完成计划，保存结果并报告阻塞"),
                      t("检查结果，修正缺漏并重新验证"),
                    ]
                ).join("\n"),
              )
            }
          >
            {t("按目标拆分")}
          </Button>
          <Input.TextArea
            rows={4}
            value={steps}
            maxLength={4000}
            onChange={(e) => setSteps(e.target.value)}
            placeholder={t("每行一个子任务，最多 12 步")}
          />
          <Button aria-pressed={execute} onClick={() => allow(!execute)}>
            {execute ? t("已允许执行，切回只读") : t("当前只读，允许执行工具操作")}
          </Button>
          <div className="chat-tools-nav">
            <small>{t("每阶段最多修正")}</small>
            {[0, 1, 2, 3].map((n) => (
              <Button
                key={n}
                size="small"
                type={limit === n ? "primary" : "text"}
                aria-pressed={limit === n}
                onClick={() => setLimit(n)}
              >
                {t("{0} 次", n)}
              </Button>
            ))}
          </div>
          <small>
            {t(
              "每步由独立只读会话验收。未通过时只修正缺口并复核，遇到阻塞或达到上限即停止。每步最多 {0} 次智能体运行，工具执行沿用上方权限。",
              2 + limit * 2,
            )}
          </small>
        </>
      )}
      <small>
        {t(
          "{0}。每步独立创建会话，使用当前 Agent 的工具权限与模型，可能产生多次调用费用。联网依赖可用的只读检索工具。",
          mode === "研究"
            ? t("研究拆题 → 多源检索 → 反证核查 → 报告 → 目标复核")
            : mode === "核查"
              ? t("提取断言 → 搜索证据 → 核查表 → 目标复核")
              : t("顺序执行各步，最后只读复核目标"),
        )}
      </small>
      <Button
        disabled={busy || !goal.trim() || (mode === "目标" && !steps.trim())}
        onClick={() => void perform(launch)}
      >
        {t("创建工作流并后台运行")}
      </Button>
      {notice && <small role="status">{notice}</small>}
      {!!jobs.length && (
        <>
          <strong>{t("本会话的后台记录")}</strong>
          <div className="chat-tools-nav">
            {jobs.map((j, i) => (
              <Button
                key={j.id}
                size="small"
                disabled={busy}
                aria-pressed={i === selected}
                onClick={() => select(i)}
              >
                {j.mode} · {j.goal.slice(0, 16)}
              </Button>
            ))}
          </div>
          <div className="chat-tools-nav">
            <small>
              {job.id} · {active?.status ?? t("读取中")}
            </small>
            <Button size="small" disabled={busy} onClick={() => refresh((n) => n + 1)}>
              {t("刷新")}
            </Button>
          </div>
          {pollError && <small role="alert">{pollError}</small>}
          {active?.error_message && <small role="alert">{active.error_message}</small>}
          {done && <strong>{t("目标复核 · {0}", verdict ?? t("模型未提供明确判定，请人工验收"))}</strong>}
          {active && job.mode !== "目标" && <Evidence outputs={active.node_outputs} />}
          {job.names.map((title, i) => {
            const node = "s" + (i + 1);
            const state = active?.node_state?.[node];
            const status = String(state?.status ?? (active?.current_node === node ? "running" : "pending"));
            const item = active?.node_outputs?.[node] as
              | {
                  text?: string;
                  conversation_id?: string;
                  reviews?: {verdict: string; reason: string; conversation_id: string}[];
                }
              | undefined;
            return (
              <section key={node} className="chat-tools-row">
                <strong>
                  {i + 1}. {title}
                </strong>
                <p>
                  {status} {String(state?.error ?? "")}
                </p>
                {item?.text && (
                  <Disclosure>
                    <DisclosureSummary>{t("查看独立结果")}</DisclosureSummary>
                    <pre className="run-data">{item.text}</pre>
                  </Disclosure>
                )}
                {item?.reviews?.map((r) => (
                  <p key={r.conversation_id}>
                    <strong>{r.verdict}</strong> · {r.reason}
                  </p>
                ))}
                {item?.conversation_id && (
                  <Button
                    size="small"
                    onClick={() => item.conversation_id && void navigate(item.conversation_id)}
                  >
                    {t("打开步骤会话")}
                  </Button>
                )}
                {active?.status === "failed" && status === "failed" && (
                  <Popconfirm
                    title={t("重试失败步骤并继续后续任务？")}
                    description={t(
                      "已成功步骤会保留。请先核实失败步骤是否已写入数据，重试可能重复写入或产生费用。",
                    )}
                    onConfirm={() =>
                      void perform(async () => {
                        setPending(node);
                        try {
                          await api.replayWorkflowNode(job.id, node);
                        } finally {
                          setPending("");
                          refresh((n) => n + 1);
                        }
                      })
                    }
                  >
                    <Button disabled={busy}>{pending === node ? t("重试中…") : t("单独重试")}</Button>
                  </Popconfirm>
                )}
              </section>
            );
          })}
          {done && (
            <>
              <strong>{t("下一步")}</strong>
              {output?.text && (
                <Button onClick={() => toDraft(output.text ?? "")}>{t("引用最终报告")}</Button>
              )}
              <Button
                onClick={() => {
                  choose("核查");
                  allow(false);
                  setGoal(output?.text || job.goal);
                  note(t("已填入待核查内容，请审阅后启动"));
                }}
              >
                {t("核查结论")}
              </Button>
              <Button
                onClick={() =>
                  toDraft(
                    "对照目标逐项找出证据不足或未完成的部分，并给出下一步行动：\n" +
                      job.goal +
                      "\n" +
                      (output?.text ?? ""),
                  )
                }
              >
                {t("检查目标缺口")}
              </Button>
              <Disclosure>
                <DisclosureSummary>{t("自动生成的 Skill 草稿")}</DisclosureSummary>
                <small>{t("包含目标和步骤，复制前请移除敏感信息。不会自动安装。")}</small>
                <Input.TextArea
                  rows={10}
                  value={skill ?? skillDraft(job)}
                  onChange={(e) => edit(e.target.value)}
                />
                <Button
                  onClick={() =>
                    void perform(async () => {
                      await navigator.clipboard.writeText(skill ?? skillDraft(job));
                      note(t("已复制 SKILL.md"));
                    })
                  }
                >
                  {t("复制 SKILL.md")}
                </Button>
              </Disclosure>
            </>
          )}
        </>
      )}
    </>
  );
}
