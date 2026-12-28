import {Button, Input, Popconfirm} from "@prism/ui";
import {FileText, PanelRightClose, Plus} from "lucide-react";
import {useEffect, useRef, useState} from "react";
import {request} from "../../../api";
import {usePreferences} from "../../../preferences/Preferences";
import type {Message} from "../../../types";
import {ChatCanvas} from "./ChatCanvas";
import {CanvasHistory} from "../history/HistoryAndUsage";
type FileDraft = {name: string; text: string};
type Snapshot = {revision: number; files: FileDraft[]};

export function CanvasFiles({
  id,
  agent,
  storageKey,
  messages,
  close,
}: {
  id: string;
  agent: string;
  storageKey: string;
  messages: Message[];
  close?: () => void;
}) {
  const {t} = usePreferences();
  const path = "/conversations/" + encodeURIComponent(id) + "/canvas";
  const cache = storageKey + ":pending";
  const [files, show] = useState<FileDraft[] | null>(null);
  const [index, select] = useState(0);
  const [name, rename] = useState("");
  const [notice, note] = useState("");
  const [blocked, block] = useState(false);
  const [reload, refresh] = useState(0);
  const [fallback, warn] = useState(false);
  const current = useRef<Snapshot>({revision: 0, files: []});
  const saving = useRef(false);
  const alive = useRef(false);
  const dirty = useRef(false);
  const [epoch, bump] = useState(0);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  function backup() {
    try {
      localStorage.setItem(cache, JSON.stringify(current.current));
      warn(false);
    } catch {
      warn(true);
    }
  }
  async function flush() {
    if (saving.current) return;
    dirty.current = false;
    saving.current = true;
    const data = current.current;
    try {
      note(t("同步中…"));
      const saved = await request<Snapshot>(path, {method: "PUT", body: JSON.stringify(data)});
      if (!alive.current) return;
      if (current.current.files === data.files) {
        current.current = saved;
        try {
          localStorage.removeItem(cache);
          localStorage.removeItem(storageKey);
        } catch {
          warn(true);
        }
        note(t("已同步 · v{0}", saved.revision));
      } else {
        current.current = {...current.current, revision: saved.revision};
        backup();
        timer.current = setTimeout(() => void flush(), 100);
      }
    } catch (e) {
      if (alive.current) {
        block(true);
        note(t("未同步，请复制备份再加载服务端版本。{0}", String(e)));
      }
    } finally {
      saving.current = false;
    }
  }
  function update(next: FileDraft[]) {
    current.current = {...current.current, files: next};
    show(next);
    backup();
    if (blocked) return;
    dirty.current = true;
    note(t("等待同步…"));
    clearTimeout(timer.current);
    timer.current = setTimeout(() => void flush(), 550);
  }
  // biome-ignore lint/correctness/useExhaustiveDependencies: Load only on workspace change or explicit reload. Edits use current.current.
  useEffect(() => {
    let valid = true;
    alive.current = true;
    let pending: Snapshot | null = null;
    let legacy: string | null = null;
    try {
      pending = JSON.parse(localStorage.getItem(cache) ?? "null");
      legacy = localStorage.getItem(storageKey);
    } catch {
      warn(true);
    }
    if (
      pending &&
      (!Array.isArray(pending.files) ||
        !pending.files.every((f) => typeof f?.name === "string" && typeof f.text === "string"))
    )
      pending = null;
    void request<Snapshot>(path)
      .then((remote) => {
        if (!valid) return;
        if (reload === 0 && pending && JSON.stringify(pending.files) !== JSON.stringify(remote.files)) {
          current.current = pending;
          show(pending.files);
          if (remote.revision !== pending.revision) {
            block(true);
            note(t("版本冲突，已保留本机草稿。请复制备份后加载服务端版本。"));
          } else void flush();
          return;
        }
        current.current = remote;
        show(remote.files);
        block(false);
        note(t("已同步 · v{0}", remote.revision));
        if (!remote.revision && legacy !== null && reload === 0)
          update([{name: t("草稿{0}.md", ""), text: legacy}]);
        else
          try {
            localStorage.removeItem(cache);
          } catch {
            warn(true);
          }
      })
      .catch((e) => {
        if (!valid) return;
        const local = pending ?? {
          revision: 0,
          files: legacy === null ? [] : [{name: t("草稿{0}.md", ""), text: legacy}],
        };
        current.current = local;
        show(local.files);
        block(true);
        note(t("服务端暂不可用，本机编辑未同步。{0}", String(e)));
      });
    return () => {
      valid = false;
      alive.current = false;
      clearTimeout(timer.current);
      if (dirty.current && !saving.current) void flush();
    };
  }, [path, cache, storageKey, reload]);
  const collapse = close && (
    <Button size="small" type="text" icon={<PanelRightClose size={15} />} onClick={close}>
      {t("收起")}
    </Button>
  );
  if (!files)
    return (
      <div className="canvas-files">
        <div className="canvas-file-tabs">
          {collapse}
          <small role="status">{t("加载画布…")}</small>
        </div>
      </div>
    );
  const file = files[index];
  const validName =
    !!name.trim() &&
    !/[/\\]/.test(name) &&
    Array.from(name).every((c) => c.charCodeAt(0) >= 32) &&
    ![".", ".."].includes(name.trim()) &&
    !files.some((f) => f.name.toLowerCase() === name.trim().toLowerCase());
  return (
    <>
      <div className="canvas-files">
        <div className="canvas-file-tabs">
          {collapse}
          <CanvasHistory
            path={path}
            disabled={blocked || saving.current || dirty.current}
            restore={(next) => {
              if (blocked || saving.current || dirty.current) return;
              select(0);
              bump((n) => n + 1);
              update(next);
            }}
          />
          {files.map((f, i) => (
            <Button
              key={f.name}
              size="small"
              aria-pressed={i === index}
              type={i === index ? "primary" : "text"}
              onClick={() => select(i)}
            >
              {f.name}
            </Button>
          ))}
          <small role="status">
            {notice}
            {fallback ? t(" · 本地存储不可用，请及时复制") : ""}
          </small>
        </div>
        <div className="canvas-file-actions">
          <Input
            size="small"
            aria-label={t("文件名")}
            prefix={<FileText size={15} aria-hidden="true" />}
            value={name}
            maxLength={100}
            placeholder={t("文件名，如 notes.md")}
            onChange={(e) => rename(e.target.value)}
          />
          <Button
            size="small"
            icon={<Plus size={14} aria-hidden="true" />}
            disabled={!validName || files.length >= 20}
            onClick={() => {
              update([...files, {name: name.trim(), text: ""}]);
              select(files.length);
              rename("");
            }}
          >
            {t("新建")}
          </Button>
          {file && (
            <>
              <Button
                size="small"
                disabled={!validName}
                onClick={() => {
                  update(files.map((f) => (f === file ? {...f, name: name.trim()} : f)));
                  rename("");
                }}
              >
                {t("重命名")}
              </Button>
              <Popconfirm
                title={t("删除 {0}？", file.name)}
                onConfirm={() => {
                  update(files.filter((f) => f !== file));
                  bump((n) => n + 1);
                  select(Math.max(0, index - 1));
                }}
              >
                <Button size="small">{t("删除")}</Button>
              </Popconfirm>
            </>
          )}
        </div>
        {blocked && (
          <div className="smart-task">
            <Button
              size="small"
              onClick={() => {
                block(false);
                void flush();
              }}
            >
              {t("重试同步")}
            </Button>
            <Popconfirm
              title={t("放弃本地修改并读取服务端文件？")}
              onConfirm={() => {
                select(0);
                refresh((n) => n + 1);
              }}
            >
              <Button size="small">{t("加载服务端版本")}</Button>
            </Popconfirm>
          </div>
        )}
      </div>
      <ChatCanvas
        key={[index, epoch, reload].join("-")}
        messages={messages}
        close={close}
        agent={agent}
        remote={{
          text: file?.text ?? null,
          save: (text) => {
            if (text === null) {
              if (files.length >= 20) {
                note(t("已达 20 个文件上限，请先释放一个标签"));
                return;
              }
              select(files.length);
              return;
            }
            if (file) update(files.map((f) => (f === file ? {...f, text} : f)));
            else {
              const title = Array.from({length: 21}, (_, i) => t("草稿{0}.md", i || "")).find(
                (n) => !files.some((f) => f.name === n),
              );
              if (title) {
                update([...files, {name: title, text}]);
                select(files.length);
              }
            }
          },
        }}
      />
    </>
  );
}
