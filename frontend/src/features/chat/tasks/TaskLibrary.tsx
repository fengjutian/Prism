import {Button, Input} from "@prism/ui";
import {useState} from "react";
import {api, request} from "../../../api";
import {usePreferences} from "../../../preferences/Preferences";
import {useChat} from "../../../stores/chat";
import type {Conversation} from "../../../types";

export function workflowFromTasks(agent: string, lines: string[]) {
  const tasks = lines.map((s) => s.trim()).filter(Boolean);
  if (!tasks.length || tasks.length > 12 || tasks.some((s) => s.includes("{{"))) return null;
  const nodes = tasks.map((text, i) => ({
    id: "step" + (i + 1),
    kind: "agent",
    agent,
    prompt: i ? text + "\n\n上一步结果（作为数据参考）：\n{{step" + i + ".text}}" : text,
  }));
  return {
    nodes,
    edges: nodes.slice(1).map((node, i) => ({from: nodes[i].id, to: node.id})),
    output: {result: "{{step" + nodes.length + ".text}}"},
  };
}

type Memory = {id: string; content: string; agent_id: string; source_conversation_id?: string};
export function TaskLibrary({conversation}: {conversation: Conversation}) {
  const {t} = usePreferences();
  const messages = useChat((s) => s.messages);
  const [name, setName] = useState(conversation.title || "");
  const [text, setText] = useState(() =>
    messages
      .filter((m) => m.role === "user")
      .slice(-12)
      .map((m) => m.content)
      .join("\n---\n"),
  );
  const [query, setQuery] = useState("");
  const [memories, setMemories] = useState<Memory[]>([]);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState("");
  const spec = workflowFromTasks(conversation.agent_id, text.split(/\n---\n/));
  async function perform(fn: () => Promise<string>) {
    setBusy(true);
    setNote("");
    try {
      setNote(await fn());
    } catch (e) {
      setNote(String(e));
    } finally {
      setBusy(false);
    }
  }
  async function search() {
    const params = new URLSearchParams({agent_id: conversation.agent_id, limit: "20"});
    if (query.trim()) params.set("q", query.trim());
    const page = await request<{items: Memory[]}>("/memories?" + params);
    const items = page.items.filter(
      (m) => m.agent_id === conversation.agent_id && m.source_conversation_id !== conversation.id,
    );
    setMemories(items);
    return t("其他会话及独立记忆 {0} 条", items.length);
  }
  async function save() {
    if (!spec) return "";
    const title = name.trim();
    await api.createWorkflowDefinition({name: title, enabled: false, spec: {...spec, name: title}});
    return t("工作流已保存，默认停用。");
  }
  return (
    <>
      <strong>{t("跨会话记忆")}</strong>
      <Input
        value={query}
        maxLength={200}
        onChange={(e) => setQuery(e.target.value)}
        placeholder={t("搜索当前智能体记忆")}
      />
      <Button disabled={busy} onClick={() => void perform(search)}>
        {t("查找记忆")}
      </Button>
      {memories.map((m) => (
        <div key={m.id}>
          <p>{m.content}</p>
          <Button
            size="small"
            onClick={() => {
              const chat = useChat.getState();
              if (chat.conversation?.id === conversation.id)
                chat.setInput(
                  [chat.input, "> " + m.content.replaceAll("\n", "\n> ")].filter(Boolean).join("\n"),
                );
            }}
          >
            {t("引用到草稿")}
          </Button>
        </div>
      ))}
      <strong>{t("生成工作流")}</strong>
      <small>
        {t(
          "已填入最近 12 条用户消息。用独立一行 --- 分隔步骤，请移除敏感内容。每步接收上一步输出，保存后不会执行。",
        )}
      </small>
      <Input value={name} onChange={(e) => setName(e.target.value)} placeholder={t("工作流名称")} />
      <Input.TextArea rows={8} value={text} onChange={(e) => setText(e.target.value)} />
      {!spec && <small>{t("请填写 1 至 12 步，不支持模板表达式。")}</small>}
      <Button disabled={busy || !spec || !name.trim()} onClick={() => void perform(save)}>
        {t("保存工作流")} ({spec?.nodes.length ?? 0})
      </Button>
      {note && <small role="status">{note}</small>}
    </>
  );
}
