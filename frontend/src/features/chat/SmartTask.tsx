import {Button, Input} from "@prism/ui";
import {ChevronDown, ChevronUp, Eye, EyeOff, PanelRightClose, PanelsTopLeft, Sparkles} from "lucide-react";
import "./chat-canvas.css";
import {useState} from "react";
import {api} from "../../api";
import {usePreferences} from "../../preferences/Preferences";
import {tr} from "../../preferences/translator";
import {CanvasEdit, type Fragment} from "./CanvasEdit";
import {Markdown} from "./messages/markdown";
import {useChat} from "../../stores/chat";
import {useWorkspace} from "../../stores/workspace";
import type {Agent, Conversation, Message} from "../../types";

export function nextSteps(text: string) {
  const options: string[][] = [];
  if (/未完成|失败|报错|阻塞|error|failed/i.test(text))
    options.push([tr("排查阻塞"), tr("列出上一步失败的原因、已生效操作和安全的恢复步骤，先不要重复执行。")]);
  if (/\x60\x60\x60|代码|函数|测试/.test(text))
    options.push([tr("补充测试"), tr("针对上面的实现给出边界用例、测试代码和预期结果。")]);
  if (/https?:|数据|调研|报告|来源/.test(text))
    options.push([tr("复核证据"), tr("逐项核对关键断言与原始来源，区分已验证、冲突和证据不足。")]);
  options.push(
    [tr("检查遗漏"), tr("对照最初需求逐项核对上面的结果，列出遗漏和下一步。")],
    [tr("整理行动项"), tr("将上面的建议整理成有依赖顺序和验收标准的行动清单。")],
  );
  return options.slice(0, 2);
}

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
  return {label: hits.map(([name]) => tr(name)).join(" · ") || tr("问答"), depth, expert, model};
}

type Props = {
  conversation?: Conversation;
  active: string;
  currentModel: string;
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
  currentModel,
  input,
  mode,
  disabled,
  changeMode,
  changeModel,
  messages,
}: Props) {
  const {t} = usePreferences();
  const agents = useWorkspace((s) => s.agents);
  const [expanded, show] = useState(false);
  const [models, setModels] = useState<string[]>([]);
  const [note, setNote] = useState("");
  const [working, setWorking] = useState(false);
  const answer = messages.at(-1);
  const plan =
    mode === "plan" && answer?.role === "assistant" && answer.content.trim() && !input.trim() ? answer : null;
  if (!plan && conversation && !input.trim() && answer?.role === "assistant" && answer.content.trim()) {
    const options = nextSteps(answer.content);
    return (
      <div className="smart-task chat-suggestions">
        <small>{t("下一步")}</small>
        {options.map(([label, prompt]) => (
          <Button
            key={label}
            size="small"
            variant="text"
            disabled={disabled}
            onClick={() => {
              const state = useChat.getState();
              if (!state.input && state.conversation?.id === conversation.id) state.setInput(prompt);
            }}
          >
            {label}
          </Button>
        ))}
      </div>
    );
  }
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
      current.setInput(t("请执行刚才确认的计划，逐项核对结果，遇到需要额外授权的操作先请求审批。"));
    } finally {
      setWorking(false);
    }
  }
  return (
    <div className="smart-task chat-suggestions">
      {plan ? (
        <>
          <small>{t("审阅上方计划，确认后可编辑执行指令再发送。")}</small>
          <Button size="small" disabled={disabled || working} onClick={() => void accept()}>
            {t("确认计划并切换执行")}
          </Button>
        </>
      ) : (
        <>
          <Button
            size="small"
            variant="text"
            className="route-toggle"
            icon={<Sparkles size={13} aria-hidden="true" />}
            aria-expanded={expanded}
            onClick={() => {
              show(!expanded);
              setNote("");
              if (!expanded)
                void api
                  .enabledModels()
                  .then((r) => setModels(r.models))
                  .catch(() => setNote(t("无法读取可用模型")));
            }}
          >
            {t("智能路由 · {0}{1}", t(depth), label)}{" "}
            {expanded ? (
              <ChevronUp size={14} aria-hidden="true" />
            ) : (
              <ChevronDown size={14} aria-hidden="true" />
            )}
          </Button>
          {expanded && (
            <>
              {mode !== "plan" && (
                <Button size="small" disabled={disabled} onClick={() => changeMode("plan")}>
                  {t("先制定计划")}
                </Button>
              )}
              {model && model !== currentModel && (
                <Button size="small" title={model} disabled={disabled} onClick={() => changeModel(model)}>
                  {t("建议切换至 {0}", model)}
                </Button>
              )}
              {expert && expert.id !== active && (
                <Button
                  size="small"
                  title={expert.name}
                  disabled={disabled || working}
                  onClick={() => void move(expert)}
                >
                  {t("仅转移草稿至 {0} 的新会话", expert.name)}
                </Button>
              )}
            </>
          )}
        </>
      )}
      {expanded && note && <small role="status">{note}</small>}
    </div>
  );
}

export function ChatCanvas({
  messages,
  close,
  storageKey,
  agent,
  remote,
}: {
  messages: Message[];
  close?: () => void;
  storageKey?: string;
  agent?: string;
  remote?: {text: string | null; save: (value: string | null) => void};
}) {
  const {t} = usePreferences();
  const stream = useChat((s) => s.streamText);
  const latest =
    stream ||
    messages
      .slice()
      .reverse()
      .find((m) => m.role === "assistant")?.content ||
    "";
  const [local, setDraft] = useState<string | null>(() => {
    try {
      return storageKey ? localStorage.getItem(storageKey) : null;
    } catch {
      return null;
    }
  });
  const [part, select] = useState<Fragment | null>(null);
  const draft = remote ? remote.text : local;
  const [markdown, preview] = useState(false);
  const [failed, fail] = useState(false);
  function save(value: string | null) {
    setDraft(value);
    select(null);
    if (remote) {
      remote.save(value);
      return;
    }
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
  const [clearing, confirmClear] = useState(false);
  return (
    <aside className="chat-canvas" aria-label={t("对话画布")}>
      <header className="canvas-heading">
        {close && !remote && (
          <Button size="small" type="text" icon={<PanelRightClose size={15} />} onClick={close}>
            {t("收起")}
          </Button>
        )}
        {close && (
          <strong>
            <PanelsTopLeft size={16} aria-hidden="true" />
            {t("对话画布")}
          </strong>
        )}
        <Button
          size="small"
          type="text"
          icon={markdown ? <EyeOff size={15} /> : <Eye size={15} />}
          aria-pressed={markdown}
          onClick={() => preview(!markdown)}
        >
          {markdown ? t("返回编辑") : t("Markdown 实时预览")}
        </Button>
      </header>
      <small className="canvas-hint" role={failed ? "alert" : undefined}>
        {failed
          ? t("浏览器保存失败，请复制备份")
          : draft === null
            ? t("跟随最新回答，编辑后停止同步")
            : remote
              ? t("编辑将自动同步至服务端")
              : storageKey
                ? t("编辑已保存在本机浏览器")
                : t("临时编辑，切换会话前请复制")}
      </small>
      <div className="canvas-editor" hidden={markdown}>
        <Input.TextArea
          aria-label={t("画布内容")}
          rows={18}
          value={text}
          onChange={(event) => save(event.target.value)}
          onSelect={(event) => {
            const {selectionStart: start, selectionEnd: end} = event.currentTarget;
            select(start < end ? {start, end, source: text} : null);
          }}
        />
      </div>
      {markdown && (
        <section className="canvas-markdown" aria-label={t("Markdown 预览")}>
          {text.trim() ? (
            <Markdown content={text} />
          ) : (
            <small className="canvas-hint">{t("暂无内容可预览")}</small>
          )}
        </section>
      )}
      <CanvasEdit text={text} part={part} agent={agent} apply={save} />
      {remote && draft !== null && (
        <Button size="small" onClick={() => save(null)}>
          {t("跟随最新回答（保留文件）")}
        </Button>
      )}
      {!remote &&
        draft !== null &&
        (clearing ? (
          <div className="smart-task">
            <small>{t("清除画布编辑？")}</small>
            <Button
              size="small"
              onClick={() => {
                save(null);
                confirmClear(false);
              }}
            >
              {t("确认恢复")}
            </Button>
            <Button size="small" onClick={() => confirmClear(false)}>
              {t("取消")}
            </Button>
          </div>
        ) : (
          <Button size="small" onClick={() => confirmClear(true)}>
            {t("恢复跟随")}
          </Button>
        ))}
      <div className="smart-task">
        <Button
          size="small"
          disabled={!text}
          onClick={() => {
            const s = useChat.getState();
            s.setInput([s.input, text].filter(Boolean).join("\n\n"));
          }}
        >
          {t("引用到输入框")}
        </Button>
        <Button
          size="small"
          disabled={!text}
          onClick={() => {
            void navigator.clipboard
              ?.writeText(text)
              .then(() => setCopy(t("已复制")))
              .catch(() => setCopy(t("请手动复制")));
          }}
        >
          {t("复制 Markdown")}
        </Button>
        <small role="status">{copy}</small>
      </div>
    </aside>
  );
}
