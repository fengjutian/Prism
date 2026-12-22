import {Button, Input, PopoverPrimitive as Popover} from "@prism/ui";
import {Bookmark, Pin, X} from "lucide-react";
import {useEffect, useState, useSyncExternalStore} from "react";
import {useAuth} from "../../stores/auth";
import {useUi} from "../../stores/ui";
import {useChat} from "../../stores/chat";
import type {Conversation} from "../../types";
import {patchDesk} from "./taskState";

type Kind = "pin" | "bookmark" | "favorite" | "lock";
type Mark = {cid: string; mid: string; agent: string; kind: Kind; text: string; tag: string};
const labels = {pin: "置顶", bookmark: "书签", favorite: "收藏", lock: "锁定上下文"};
function subscribe(fn: () => void) {
  window.addEventListener("storage", fn);
  window.addEventListener("chat-shelf", fn);
  return () => {
    window.removeEventListener("storage", fn);
    window.removeEventListener("chat-shelf", fn);
  };
}
function useLocal<T>(key: string) {
  const raw = useSyncExternalStore(
    subscribe,
    () => {
      try {
        return localStorage.getItem(key);
      } catch {
        return null;
      }
    },
    () => null,
  );
  let list: T[] = [];
  try {
    const data = JSON.parse(raw ?? "[]");
    if (Array.isArray(data)) list = data;
  } catch {
    /* Ignore unreadable data. */
  }
  function save(next: T[]) {
    try {
      localStorage.setItem(key, JSON.stringify(next));
      window.dispatchEvent(new Event("chat-shelf"));
    } catch {
      useUi.getState().setError("本地存储不可用，请检查浏览器空间");
    }
  }
  return [list, save] as const;
}
function useMarks() {
  const owner = useAuth((s) => s.me?.key_id);
  const [marks, save] = useLocal<Mark>("prism:marks:" + owner);
  return {owner, marks, save};
}
export function MessageMark({
  cid,
  mid,
  text,
  answer,
}: {
  cid: string;
  mid: string;
  text: string;
  answer: boolean;
}) {
  const {owner, marks, save} = useMarks();
  const [open, toggle] = useState(false);
  if (!owner) return null;
  const marked = marks.filter((m) => m.cid === cid && m.mid === mid);
  function change(kind: Kind) {
    const chat = useChat.getState().conversation;
    if (chat?.id !== cid) return;
    const existing = marked.find((m) => m.kind === kind);
    if (!existing && kind === "lock" && marks.filter((m) => m.cid === cid && m.kind === "lock").length >= 5) {
      useUi.getState().setNotice("最多锁定 5 条消息，请先解除一条。");
      return;
    }
    if (existing) save(marks.filter((m) => m !== existing));
    else
      save([
        {
          kind,
          cid,
          mid,
          text: kind === "favorite" ? text : text.slice(0, kind === "lock" ? 1500 : 240),
          agent: chat.agent_id,
          tag: "",
        },
        ...marks.filter((m) => kind !== "pin" || m.kind !== "pin" || m.cid !== cid),
      ]);
    toggle(false);
  }
  return (
    <Popover.Root open={open} onOpenChange={toggle}>
      <Popover.Trigger className="mark-trigger" aria-label="消息标记" title="置顶、书签与收藏">
        <Bookmark size={15} fill={marked.length ? "currentColor" : "none"} />
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Positioner sideOffset={5} className="mark-float">
          <Popover.Popup className="mark-menu">
            <Button
              size="small"
              type="text"
              onClick={() => {
                const state = useChat.getState();
                if (state.conversation?.id === cid)
                  state.setInput(
                    [
                      state.input,
                      text
                        .split("\n")
                        .map((s) => "> " + s)
                        .join("\n") + "\n\n",
                    ]
                      .filter(Boolean)
                      .join("\n"),
                  );
                toggle(false);
              }}
            >
              引用整条回复
            </Button>
            {(["pin", "bookmark", "favorite", "lock"] as const)
              .filter((k) => answer || k !== "favorite")
              .map((k) => (
                <Button key={k} size="small" type="text" onClick={() => change(k)}>
                  {marked.some((m) => m.kind === k) ? "取消" : ""}
                  {labels[k]}
                </Button>
              ))}
            <small>锁定后每次普通对话附带前 1500 字，最多 5 条。</small>
          </Popover.Popup>
        </Popover.Positioner>
      </Popover.Portal>
    </Popover.Root>
  );
}
export function ChatShelf({
  chat,
  items,
  open,
}: {
  chat: Conversation;
  items: Conversation[];
  open: (c: Conversation) => void;
}) {
  const {owner, marks, save} = useMarks();
  const [ids, store] = useLocal<string>("prism:tabs:" + JSON.stringify([owner, chat.agent_id]));
  const pin = marks.find((m) => m.kind === "pin" && m.cid === chat.id);
  const locked = marks.filter((m) => m.kind === "lock" && m.cid === chat.id);
  const tabs = Array.from(new Set([...ids, chat.id]))
    .map((id) => items.find((c) => c.id === id) ?? (id === chat.id ? chat : null))
    .filter((c): c is Conversation => !!c && c.agent_id === chat.agent_id);
  useEffect(() => {
    if (owner && !ids.includes(chat.id)) store([...ids.slice(-11), chat.id]);
  }, [owner, chat.id, ids, store]);
  if (!owner) return null;
  return (
    <>
      {locked.length > 0 && (
        <div className="smart-task">
          <small>随消息发送 · 已锁定 {locked.length}/5</small>
          {locked.map((m, i) => (
            <Button
              size="small"
              key={m.mid}
              title={m.text}
              onClick={() => save(marks.filter((item) => item !== m))}
            >
              解除 {i + 1} · {m.text.slice(0, 12)}
            </Button>
          ))}
        </div>
      )}
      {tabs.length > 1 && (
        <nav className="chat-tab-strip" aria-label="对话标签页">
          {tabs.map((c, i) => (
            <div key={c.id} className={chat.id === c.id ? "chosen" : ""}>
              <Button
                size="small"
                type="text"
                aria-pressed={c.id === chat.id}
                title={c.title}
                onClick={() => {
                  if (c.id !== chat.id) open(c);
                }}
              >
                {c.title.slice(0, 18)}
              </Button>
              <Button
                size="small"
                type="text"
                aria-label={"关闭标签 " + c.title}
                icon={<X size={13} />}
                onClick={() => {
                  if (chat.id === c.id) open(tabs[i + 1] ?? tabs[i - 1]);
                  store(ids.filter((t) => t !== c.id));
                }}
              />
            </div>
          ))}
        </nav>
      )}
      {pin && (
        <div className="chat-pin">
          <Pin size={14} />
          <Button type="text" size="small" onClick={() => patchDesk(chat.id, {locate: pin.mid})}>
            {pin.text.slice(0, 80)}
          </Button>
          <Button
            size="small"
            aria-label="取消置顶"
            type="text"
            icon={<X size={14} />}
            onClick={() => save(marks.filter((m) => m !== pin))}
          />
        </div>
      )}
    </>
  );
}
export function SavedMessages({
  agent,
  navigate,
}: {
  agent: string;
  navigate: (cid: string, mid: string) => void;
}) {
  const {marks, save} = useMarks();
  const [q, search] = useState("");
  const [kind, filter] = useState<Kind>("bookmark");
  const rows = marks.filter(
    (m) =>
      m.agent === agent &&
      m.kind === kind &&
      (m.text + " " + m.tag).toLowerCase().includes(q.trim().toLowerCase()),
  );
  return (
    <>
      <small>当前智能体 · 标记与收藏保存在本机浏览器。书签保存前 240 字，收藏保存回答全文。</small>
      <div className="chat-tools-nav">
        {(["bookmark", "favorite", "pin", "lock"] as const).map((k) => (
          <Button key={k} type={kind === k ? "primary" : "text"} size="small" onClick={() => filter(k)}>
            {labels[k]}
          </Button>
        ))}
      </div>
      <Input placeholder="搜索内容或主题" value={q} onChange={(e) => search(e.target.value)} />
      {!rows.length && <small>没有匹配的记录。可从消息下方的书签图标添加。</small>}
      {rows.map((row) => (
        <section key={row.cid + row.mid} className="chat-tools-row">
          <pre className="run-data">{row.text}</pre>
          <Input
            placeholder="添加主题"
            value={row.tag}
            maxLength={60}
            onChange={(e) => save(marks.map((m) => (m === row ? {...m, tag: e.target.value} : m)))}
          />
          <div className="chat-tools-nav">
            <Button size="small" onClick={() => navigate(row.cid, row.mid)}>
              定位原文
            </Button>
            <Button size="small" onClick={() => save(marks.filter((m) => m !== row))}>
              移除
            </Button>
          </div>
        </section>
      ))}
    </>
  );
}
