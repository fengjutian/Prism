import {Button} from "@prism/ui";
import {useState} from "react";
import {api} from "../../../api";
import {usePreferences} from "../../../preferences/Preferences";
import {useChat} from "../../../stores/chat";
import {useWorkspace} from "../../../stores/workspace";
import type {KnowledgeBase, Message} from "../../../types";

export function ChatReferences({
  input,
  bases,
  attach,
  blocked,
}: {
  input: string;
  bases: KnowledgeBase[];
  attach: (id: string) => void;
  blocked: boolean;
}) {
  const {t} = usePreferences();
  const agents = useWorkspace((s) => s.agents);
  const chats = useChat((s) => s.conversations);
  const active = useChat((s) => s.conversation);
  const [pending, set] = useState(false);
  const [error, report] = useState("");
  const [source, read] = useState<{title: string; messages: Message[]}>();
  const prefix = input.slice(0, input.lastIndexOf("@"));
  const query = input.slice(prefix.length + 1).toLowerCase();
  const matches = (name: string) => name.toLowerCase().includes(query);
  const current = () => {
    const state = useChat.getState();
    return !state.busy && state.input === input && state.conversation?.id === active?.id;
  };
  async function perform(fn: () => Promise<void>) {
    set(true);
    report("");
    try {
      await fn();
    } catch (e) {
      report(String(e));
    } finally {
      set(false);
    }
  }
  return (
    <>
      {agents
        .filter((a) => a.id !== active?.agent_id && matches(a.name))
        .slice(0, 4)
        .map((a) => (
          <Button
            size="small"
            key={a.id}
            disabled={blocked || pending}
            title={t("新建只读计划会话并转移文字草稿，不自动发送。有附件时请先移除。")}
            onClick={() =>
              void perform(async () => {
                const created = await api.createConversation(a.id, "plan");
                if (!current()) return;
                useWorkspace.getState().setActive(a.id);
                await useChat.getState().load(a.id, created);
                const state = useChat.getState();
                if (state.conversation?.id === created.id && !state.input) state.setInput(prefix);
              })
            }
          >
            {t("新会话 · {0}", a.name)}
          </Button>
        ))}
      {bases
        .filter((b) => matches(b.name))
        .slice(0, 4)
        .map((b) => (
          <Button
            size="small"
            disabled={pending}
            key={b.id}
            onClick={() => {
              attach(b.id);
              useChat.getState().setInput(prefix);
            }}
          >
            {t("挂载库 · {0}", b.name)}
          </Button>
        ))}
      {chats
        .filter((c) => c.id !== active?.id && matches(c.title))
        .slice(0, 5)
        .map((c) => (
          <Button
            size="small"
            disabled={pending}
            key={c.id}
            onClick={() =>
              void perform(async () => {
                let page = await api.messages(c.id, 0, 20);
                if (page.total > 20) page = await api.messages(c.id, page.total - 20, 20);
                if (current()) read({title: c.title, messages: page.items});
              })
            }
          >
            {t("引用 · {0}", c.title.slice(0, 22))}
          </Button>
        ))}
      {source && (
        <div className="chat-reference-list">
          <small>{t("{0} · 选择最近消息，引用前 4000 字", source.title)}</small>
          {source.messages
            .filter((m) => ["user", "assistant"].includes(m.role))
            .map((m) => (
              <Button
                key={m.id}
                type="text"
                size="small"
                onClick={() => {
                  if (current())
                    useChat.getState().setInput(
                      prefix +
                        "\n" +
                        t("引用《{0}》", source.title) +
                        "\n" +
                        m.content
                          .slice(0, 4000)
                          .split("\n")
                          .map((s) => "> " + s)
                          .join("\n") +
                        "\n\n",
                    );
                }}
              >
                {m.role === "user" ? t("问") : t("答")} · {m.content.slice(0, 36)}
              </Button>
            ))}
        </div>
      )}
      {error && <small role="alert">{error}</small>}
    </>
  );
}
