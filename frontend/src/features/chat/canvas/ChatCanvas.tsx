import {Button, Input} from "@prism/ui";
import {Eye, EyeOff, PanelRightClose, PanelsTopLeft} from "lucide-react";
import "./chat-canvas.css";
import {useState} from "react";
import {usePreferences} from "../../../preferences/Preferences";
import {CanvasEdit, type Fragment} from "./CanvasEdit";
import {Markdown} from "../messages/markdown";
import {useChat} from "../../../stores/chat";
import type {Message} from "../../../types";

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
