import {Button, Input, Popconfirm} from "@prism/ui";
import {useState} from "react";
import {api} from "../../api";
import {CanvasEdit, type Fragment} from "./CanvasEdit";
import {useChat} from "../../stores/chat";
import {useWorkspace} from "../../stores/workspace";
import type {Agent, Conversation, Message} from "../../types";

const intents = [
  [
    "编程",
    /代码|开发|编程|修复|测试|重构|python|debug|coding|programming|developer|engineer|typescript|\b(code|implement|refactor|pytest)\b/i,
  ],
  ["调研", /调研|查找|搜索|检索|搜集|查询|research|search|browse/i],
  ["文档", /文档|文件|表格|报告|幻灯片|写作|excel|pdf|ppt|docx|writer|report/i],
  ["执行", /执行|启动|部署|修改|创建|运维|deploy|devops|shell|\b(run|create)\b/i],
] as const;

export function routeDraft(text: string, agents: Agent[], models: string[], active: string) {
  const hits = intents.filter(([, pattern]) => pattern.test(text));
  const steps = text.split(/\n|[;；]|然后|最后|\bthen\b/i).filter((s) => s.trim()).length;
  const score =
    Math.max(0, steps - 1) +
    hits.length +
    Number(text.length > 500) +
    Number(/复杂|架构|多步骤|迁移|全面/.test(text));
  const depth = score >= 3 ? "复杂" : score ? "标准" : "简单";
  const ranked = agents
    .filter((a) => !a.is_eval)
    .map((agent) => {
      const skills = [agent.description, ...(agent.skill_names ?? []), ...(agent.tool_names ?? [])].join(" ");
      return {
        agent,
        points: hits.reduce(
          (sum, [, pattern], i) =>
            sum + (pattern.test(agent.name) ? 4 : pattern.test(skills) ? 2 : 0) * (i === 0 ? 2 : 1),
          0,
        ),
      };
    })
    .sort((a, b) => b.points - a.points || Number(b.agent.id === active) - Number(a.agent.id === active));
  const expert = ranked[0]?.points ? ranked[0].agent : undefined;
  const light = /mini|flash|lite|nano|haiku|small/i;
  const model =
    depth === "简单"
      ? models.find((m) => light.test(m))
      : depth === "复杂"
        ? models.find(
            (m) => !light.test(m) && /pro|reason|opus|sonnet|thinking|large|gpt-5|deepseek-r1/i.test(m),
          )
        : undefined;
  return {label: hits.map(([name]) => name).join(" · ") || "问答", depth, expert, model};
}

type Props = {
  conversation?: Conversation;
  active: string;
  input: string;
  mode: string;
  disabled: boolean;
  changeMode: (mode: "plan" | "craft") => void;
  changeModel: (model: string) => void;
  messages: Message[];
};
export function SmartTask({
  conversation,
  active,
  input,
  mode,
  disabled,
  changeMode,
  changeModel,
  messages,
}: Props) {
  const agents = useWorkspace((s) => s.agents);
  const [expanded, show] = useState(false);
  const [models, setModels] = useState<string[]>([]);
  const [note, setNote] = useState("");
  const [working, setWorking] = useState(false);
  const answer = messages.at(-1);
  const plan =
    mode === "plan" && answer?.role === "assistant" && answer.content.trim() && !input.trim() ? answer : null;
  if (!plan && (!input.trim() || input.startsWith("/"))) return null;
  const {label, depth, expert, model} = routeDraft(input, agents, models, active);
  async function move(target: Agent) {
    setWorking(true);
    try {
      const created = await api.createConversation(target.id, "plan");
      const chat = useChat.getState();
      if (
        useWorkspace.getState().activeAgentId !== active ||
        chat.input !== input ||
        chat.busy ||
        chat.conversation?.id !== conversation?.id
      )
        return;
      useWorkspace.getState().setActive(target.id);
      await chat.load(target.id, created);
      if (useChat.getState().conversation?.id === created.id) useChat.getState().setInput(input);
    } catch (e) {
      setNote(String(e));
    } finally {
      setWorking(false);
    }
  }
  async function accept() {
    if (!conversation || !plan) return;
    setWorking(true);
    try {
      await useChat.getState().changeMode("craft");
      const current = useChat.getState();
      if (
        current.conversation?.id !== conversation.id ||
        current.conversation.mode !== "craft" ||
        current.input ||
        current.messages.at(-1)?.id !== plan.id
      )
        return;
      current.setInput("请执行刚才确认的计划，逐项核对结果，遇到需要额外授权的操作先请求审批。");
    } finally {
      setWorking(false);
    }
  }
  return (
    <div className="smart-task">
      {plan ? (
        <>
          <small>审阅上方计划，确认后可编辑执行指令再发送。</small>
          <Button size="small" disabled={disabled || working} onClick={() => void accept()}>
            确认计划并切换执行
          </Button>
        </>
      ) : (
        <>
          <Button
            size="small"
            variant="text"
            aria-expanded={expanded}
            onClick={() => {
              show(!expanded);
              setNote("");
              if (!expanded)
                void api
                  .enabledModels()
                  .then((r) => setModels(r.models))
                  .catch(() => setNote("无法读取可用模型"));
            }}
          >
            {label} · {depth} · {expanded ? "收起" : "智能路由"}
          </Button>
          {expanded && (
            <>
              {mode !== "plan" && (
                <Button size="small" disabled={disabled} onClick={() => changeMode("plan")}>
                  先制定计划
                </Button>
              )}
              {model && model !== conversation?.model ? (
                <Button size="small" disabled={disabled} onClick={() => changeModel(model)}>
                  使用 {model}
                </Button>
              ) : (
                <small>沿用当前模型</small>
              )}
              {expert && expert.id !== active ? (
                <Button size="small" disabled={disabled || working} onClick={() => void move(expert)}>
                  仅转移草稿至 {expert.name} 的新会话
                </Button>
              ) : (
                <small>沿用当前智能体</small>
              )}
            </>
          )}
        </>
      )}
      {note && <small role="status">{note}</small>}
    </div>
  );
}

export function ChatCanvas({
  messages,
  close,
  storageKey,
  agent,
}: {
  messages: Message[];
  close: () => void;
  storageKey?: string;
  agent?: string;
}) {
  const stream = useChat((s) => s.streamText);
  const latest =
    stream ||
    messages
      .slice()
      .reverse()
      .find((m) => m.role === "assistant")?.content ||
    "";
  const [draft, setDraft] = useState<string | null>(() => {
    try {
      return storageKey ? localStorage.getItem(storageKey) : null;
    } catch {
      return null;
    }
  });
  const [part, select] = useState<Fragment | null>(null);
  const [failed, fail] = useState(false);
  function save(value: string | null) {
    setDraft(value);
    select(null);
    if (!storageKey) return;
    try {
      if (value === null) localStorage.removeItem(storageKey);
      else localStorage.setItem(storageKey, value);
      fail(false);
    } catch {
      fail(true);
    }
  }
  const text = draft ?? latest;
  const [copy, setCopy] = useState("");
  return (
    <aside className="chat-canvas" aria-label="对话画布">
      <div className="smart-task">
        <strong>对话画布</strong>
        <Button size="small" onClick={close}>
          收起
        </Button>
      </div>
      <small>
        {failed
          ? "浏览器保存失败，请复制备份"
          : draft === null
            ? "跟随最新回答，编辑后停止同步"
            : storageKey
              ? "编辑已保存在本机浏览器"
              : "临时编辑，切换会话前请复制"}
      </small>
      <Input.TextArea
        aria-label="画布内容"
        rows={18}
        value={text}
        onChange={(event) => save(event.target.value)}
        onSelect={(event) => {
          const {selectionStart: start, selectionEnd: end} = event.currentTarget;
          select(start < end ? {start, end, source: text} : null);
        }}
      />
      <CanvasEdit text={text} part={part} agent={agent} apply={save} />
      {draft !== null && (
        <Popconfirm title="清除画布编辑并重新跟随最新回答？" onConfirm={() => save(null)}>
          <Button size="small">恢复跟随</Button>
        </Popconfirm>
      )}
      <div className="smart-task">
        <Button
          size="small"
          disabled={!text}
          onClick={() => {
            const s = useChat.getState();
            s.setInput([s.input, text].filter(Boolean).join("\n\n"));
          }}
        >
          引用到输入框
        </Button>
        <Button
          size="small"
          disabled={!text}
          onClick={() => {
            void navigator.clipboard
              ?.writeText(text)
              .then(() => setCopy("已复制"))
              .catch(() => setCopy("请手动复制"));
          }}
        >
          复制 Markdown
        </Button>
        <small role="status">{copy}</small>
      </div>
    </aside>
  );
}
