import {Button, Input} from "@prism/ui";
import {ChevronDown, ChevronUp, X} from "lucide-react";
import {useEffect, useMemo, useRef, useState} from "react";
import {usePreferences} from "../../../preferences/Preferences";
import {useChat} from "../../../stores/chat";
import type {Message} from "../../../types";
import {patchDesk, useTasks} from "../taskState";

export function findExcerpts(messages: readonly Message[], query: string, role: string) {
  const needle = query.trim().toLowerCase();
  if (!needle) return [];
  return messages.flatMap((m) => {
    if (!["assistant", "user"].includes(m.role) || (role && m.role !== role)) return [];
    const start = m.content.toLowerCase().indexOf(needle);
    if (start < 0) return [];
    const end = start + needle.length;
    return [
      {
        id: m.id,
        role: m.role,
        before: m.content.slice(Math.max(0, start - 42), start),
        match: m.content.slice(start, end),
        after: m.content.slice(end, end + 60),
      },
    ];
  });
}

export function ConversationFind({
  id,
  messages,
  prefix,
}: {
  id: string;
  messages: readonly Message[];
  prefix: string;
}) {
  const en = usePreferences().language === "en";
  const seed = useTasks((s) => s.byId[id]?.findQuery);
  const [query, setQuery] = useState("");
  const [role, filter] = useState("");
  const [index, move] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  const open = seed !== undefined;
  const hits = useMemo(
    () =>
      open
        ? findExcerpts(
            messages.filter((m) => m.conversation_id === id),
            query,
            role,
          )
        : [],
    [messages, query, role, open, id],
  );
  const cursor = Math.min(index, Math.max(0, hits.length - 1));
  const hit = hits[cursor];
  function close() {
    patchDesk(id, {findQuery: undefined});
  }
  useEffect(() => {
    function key(e: KeyboardEvent) {
      if (
        open &&
        e.key === "Escape" &&
        !e.isComposing &&
        !e.defaultPrevented &&
        document.activeElement?.closest(".chat-find")
      ) {
        patchDesk(id, {findQuery: undefined});
        return;
      }
      if (
        !(e.ctrlKey || e.metaKey) ||
        e.altKey ||
        e.shiftKey ||
        e.key.toLowerCase() !== "f" ||
        e.defaultPrevented ||
        !messages.length
      )
        return;
      if (
        document.querySelector('[role="dialog"][data-open], [aria-modal="true"]') ||
        document.activeElement?.closest(".chat-canvas")
      )
        return;
      e.preventDefault();
      if (open) input.current?.select();
      else patchDesk(id, {findQuery: ""});
    }
    document.addEventListener("keydown", key);
    return () => document.removeEventListener("keydown", key);
  }, [id, open, messages.length]);
  useEffect(() => {
    if (seed === undefined) return;
    setQuery(seed);
    filter("");
    move(0);
    const timer = setTimeout(() => input.current?.select(), 0);
    return () => clearTimeout(timer);
  }, [seed]);
  const targetId = hit?.id;
  useEffect(() => {
    if (!targetId) return;
    const target = document.getElementById(prefix + "-" + targetId);
    if (!target) return;
    target.scrollIntoView?.({block: "center"});
    target.classList.add("chat-find-target");
    return () => target.classList.remove("chat-find-target");
  }, [targetId, prefix]);
  if (!open) return null;
  function step(delta: number) {
    if (hits.length) move((cursor + delta + hits.length) % hits.length);
  }
  function quote() {
    const state = useChat.getState();
    if (!hit || state.conversation?.id !== id) return;
    const text = (hit.before + hit.match + hit.after)
      .trim()
      .split("\n")
      .map((line) => "> " + line)
      .join("\n");
    state.setInput([state.input, text + "\n\n"].filter(Boolean).join("\n"));
    close();
    document.querySelector<HTMLTextAreaElement>(".chat-workspace .composer textarea")?.focus();
  }
  return (
    <section className="chat-find" aria-label={en ? "Find in conversation" : "查找当前对话"}>
      <div className="chat-find-line">
        <Input
          ref={input}
          aria-label={en ? "Find text" : "查找内容"}
          placeholder={en ? "Find in this conversation" : "查找当前对话 · Enter 下一条"}
          maxLength={150}
          value={query}
          onChange={(e) => {
            setQuery(e.target.value);
            move(0);
          }}
          onKeyDown={(e) => {
            if (e.nativeEvent.isComposing) return;
            if (e.key === "Escape") {
              e.preventDefault();
              close();
            }
            if (e.key === "Enter") {
              e.preventDefault();
              step(e.shiftKey ? -1 : 1);
            }
          }}
        />
        <small role="status">
          {hits.length
            ? cursor + 1 + " / " + hits.length
            : query.trim()
              ? en
                ? "No matches"
                : "无匹配"
              : ""}
        </small>
        <Button
          size="small"
          aria-label={en ? "Previous" : "上一条"}
          icon={<ChevronUp size={15} />}
          disabled={!hit}
          onClick={() => step(-1)}
        />
        <Button
          size="small"
          aria-label={en ? "Next" : "下一条"}
          icon={<ChevronDown size={15} />}
          disabled={!hit}
          onClick={() => step(1)}
        />
        <Button
          size="small"
          aria-label={en ? "Close search" : "关闭查找"}
          icon={<X size={15} />}
          onClick={close}
        />
      </div>
      <div className="chat-find-line">
        {["", "user", "assistant"].map((r, i) => (
          <Button
            key={r || "all"}
            size="small"
            type={r === role ? "primary" : "text"}
            aria-pressed={role === r}
            onClick={() => {
              filter(r);
              move(0);
            }}
          >
            {(en ? ["All", "Questions", "Answers"] : ["全部", "提问", "回答"])[i]}
          </Button>
        ))}
        {hit && (
          <Button size="small" onClick={quote}>
            {en ? "Quote excerpt" : "引用片段"}
          </Button>
        )}
      </div>
      {hit && (
        <div className="chat-find-preview">
          {hit.before}
          <mark>{hit.match}</mark>
          {hit.after}
        </div>
      )}
    </section>
  );
}
