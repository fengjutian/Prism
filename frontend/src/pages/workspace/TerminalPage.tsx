import {Alert, Button, CopyButton, Modal, Select, Spin, Tag, Tooltip, UnstyledButton} from "@prism/ui";
import {useCallback, useEffect, useMemo, useRef, useState} from "react";
import {
  CornerDownLeft,
  Download,
  Eraser,
  FolderOpen,
  Info,
  Plus,
  RotateCcw,
  ShieldCheck,
  TerminalSquare,
  TriangleAlert,
  X,
} from "lucide-react";
import {api, ApiError, terminalExecStream, terminalSessionExecStream} from "../../api";
import {usePreferences} from "../../preferences/Preferences";
import {useAuth} from "../../stores/auth";
import {useUi} from "../../stores/ui";
import {fileSize} from "../../shared/format";
import type {
  TerminalCommandResult,
  TerminalSession,
  TerminalSessionCommand,
  TerminalSessionCommandResult,
  TerminalSessionFile,
} from "../../types";
import "./terminal.css";

interface Entry {
  id: number;
  command: string;
  stdout: string;
  stderr: string;
  status: string;
  exitCode: number | null;
  durationMs: number;
  truncated: boolean;
}

interface Command {
  name: string;
  description: string;
}

interface ExecResult {
  status: string;
  exit_code: number | null;
  stdout: string;
  stderr: string;
  stdout_truncated: boolean;
  stderr_truncated: boolean;
  duration_ms: number;
}

type Mode = "once" | "session";

const HISTORY_KEY = "prism.terminal.history";
const DEFAULT_TIMEOUT_SECONDS = 5;
const COMMAND_EXAMPLES: Record<string, string> = {
  pwd: "pwd",
  ls: "ls -la",
  cat: "cat README.md",
  head: "head -n 20 README.md",
  tail: "tail -n 50 output/log.txt",
  wc: "wc -l README.md",
  grep: "grep -r todo .",
  find: "find . -name '*.md'",
  du: "du -sh .",
  df: "df -h",
  file: "file README.md",
  stat: "stat README.md",
  sort: "sort names.txt",
  uniq: "uniq names.txt",
  cut: "cut -d, -f1 data.csv",
  tr: "tr a-z A-Z",
  echo: "echo hello",
  env: "env",
  uname: "uname -a",
  whoami: "whoami",
  id: "id",
  date: "date",
  cd: "cd output",
};

function readStoredHistory(): string[] {
  try {
    const parsed = JSON.parse(localStorage.getItem(HISTORY_KEY) ?? "[]") as unknown;
    if (!Array.isArray(parsed)) return [];
    return parsed.filter((item): item is string => typeof item === "string").slice(-100);
  } catch {
    return [];
  }
}

function historyEntry(item: TerminalSessionCommand, index: number): Entry {
  return {
    id: -(index + 1),
    command: item.command,
    stdout: item.stdout,
    stderr: item.stderr,
    status: item.status,
    exitCode: item.exit_code,
    durationMs: item.duration_ms,
    truncated: false,
  };
}

/**
 * 受控命令控制台。
 *
 * 只允许白名单命令（ls / cat / grep / find …），每次执行都是一个**独立容器**：
 * 命令之间不保留工作区状态。这里不是 shell——`; | & $ > <` 与换行都会被拒绝。
 *
 * **会话模式**（服务端开了 `TERMINAL_SESSIONS_ENABLED` 才有）：
 * 命令之间共享同一个会话工作区，会话有存活上限，关掉即回收。
 * 白名单与参数引用完全一样——会话只是多了一份「工作区能留住」的状态。
 */
export function TerminalPage() {
  const {t} = usePreferences();
  const handle = useUi((state) => state.handle);
  const me = useAuth((state) => state.me);
  const canWrite = me?.permissions.includes("write:agents") ?? false;
  const [catalog, setCatalog] = useState<Command[]>([]);
  const [maxChars, setMaxChars] = useState(500);
  const [maxTimeout, setMaxTimeout] = useState(10);
  const [timeoutSeconds, setTimeoutSeconds] = useState(DEFAULT_TIMEOUT_SECONDS);
  const [sessionsEnabled, setSessionsEnabled] = useState(false);
  // 执行后端是**部署属性**：host 表示宿主直跑（非隔离），由服务端决定。
  const [backend, setBackend] = useState<"executor" | "host">("executor");
  const [mode, setMode] = useState<Mode>("once");
  const [sessions, setSessions] = useState<TerminalSession[]>([]);
  const [session, setSession] = useState<TerminalSession | null>(null);
  const [command, setCommand] = useState("");
  const [entries, setEntries] = useState<Entry[]>([]);
  const [history, setHistory] = useState<string[]>(readStoredHistory);
  const [historyIndex, setHistoryIndex] = useState(-1);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [filesOpen, setFilesOpen] = useState(false);
  const [filesLoading, setFilesLoading] = useState(false);
  const [files, setFiles] = useState<TerminalSessionFile[]>([]);
  const [busy, setBusy] = useState(false);
  const [creating, setCreating] = useState(false);
  const [clock, setClock] = useState(() => Date.now());
  const endRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const draft = useRef("");
  const historyRequest = useRef(0);
  const abortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    try {
      localStorage.setItem(HISTORY_KEY, JSON.stringify(history));
    } catch {
      /* 存储不可用时静默降级，不影响执行。 */
    }
  }, [history]);

  useEffect(
    () => () => {
      abortRef.current?.abort();
    },
    [],
  );

  useEffect(() => {
    void api
      .terminalCommands()
      .then((value) => {
        setCatalog(
          value.commands.length > 0
            ? value.commands
            : value.allowed_commands.map((name) => ({name, description: ""})),
        );
        setMaxChars(value.max_command_chars);
        setMaxTimeout(value.max_timeout_seconds);
        setTimeoutSeconds((current) => Math.min(current, value.max_timeout_seconds));
        setSessionsEnabled(value.sessions_enabled);
        setBackend(value.backend === "host" ? "host" : "executor");
      })
      .catch((error) => handle(error));
  }, [handle]);

  // biome-ignore lint/correctness/useExhaustiveDependencies: entries 变化时贴底，效果体内无需读取
  useEffect(() => {
    endRef.current?.scrollIntoView?.({block: "end"});
  }, [entries]);

  // 会话到期倒计时：只在有活跃会话时走时钟。
  useEffect(() => {
    if (mode !== "session" || !session) return;
    const timer = setInterval(() => setClock(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [mode, session]);

  const loadSessionHistory = useCallback(
    async (id: string) => {
      const request = ++historyRequest.current;
      setHistoryLoading(true);
      setEntries([]);
      try {
        const detail = await api.terminalSession(id);
        if (request !== historyRequest.current) return;
        setEntries(detail.history.map(historyEntry));
      } catch (error) {
        if (request === historyRequest.current) handle(error);
      } finally {
        if (request === historyRequest.current) setHistoryLoading(false);
      }
    },
    [handle],
  );

  const refreshSessions = useCallback(async () => {
    try {
      const body = await api.terminalSessions();
      setSessions(body.sessions);
    } catch (error) {
      handle(error);
    }
  }, [handle]);

  const createSession = useCallback(async () => {
    if (!canWrite) return null;
    setCreating(true);
    try {
      const created = await api.terminalCreateSession();
      setSession(created);
      setEntries([]);
      setSessions((current) => [created, ...current.filter((item) => item.id !== created.id)]);
      return created;
    } catch (error) {
      handle(error);
      return null;
    } finally {
      setCreating(false);
    }
  }, [canWrite, handle]);

  const closeSession = useCallback(
    async (id: string) => {
      if (!canWrite) return;
      setBusy(true);
      try {
        await api.terminalCloseSession(id);
        setSession((current) => (current?.id === id ? null : current));
        historyRequest.current += 1;
        setEntries([]);
        setHistoryLoading(false);
        await refreshSessions();
      } catch (error) {
        handle(error);
      } finally {
        setBusy(false);
      }
    },
    [canWrite, handle, refreshSessions],
  );

  // 切到会话模式时先拉一次会话列表（没有会话就建一个）。
  useEffect(() => {
    if (mode !== "session") return;
    void refreshSessions();
  }, [mode, refreshSessions]);

  // 会话被服务端回收后，本地持有的句柄就失效了：执行报 404 时清掉。
  const dropSession = useCallback(() => {
    setSession(null);
    historyRequest.current += 1;
    setEntries([]);
    setHistoryLoading(false);
    void refreshSessions();
  }, [refreshSessions]);

  const record = useCallback((text: string, result: ExecResult, pendingId?: number) => {
    const entry: Entry = {
      id: pendingId ?? Date.now(),
      command: text,
      stdout: result.stdout,
      stderr: result.stderr,
      status: result.status,
      exitCode: result.exit_code,
      durationMs: result.duration_ms,
      truncated: result.stdout_truncated || result.stderr_truncated,
    };
    setEntries((current) => {
      if (pendingId != null) {
        const index = current.findIndex((item) => item.id === pendingId);
        if (index >= 0) {
          const next = [...current];
          next[index] = entry;
          return next;
        }
      }
      return [...current, entry].slice(-50);
    });
    setHistory((current) =>
      current[current.length - 1] === text ? current : [...current, text].slice(-100),
    );
    setHistoryIndex(-1);
  }, []);

  async function executeCommand(text: string) {
    if (!text || busy || historyLoading || !canWrite) return;
    setBusy(true);
    const pendingId = Date.now();
    const controller = new AbortController();
    abortRef.current = controller;
    setEntries((current) =>
      [
        ...current,
        {
          id: pendingId,
          command: text,
          stdout: "",
          stderr: "",
          status: "running",
          exitCode: null,
          durationMs: 0,
          truncated: false,
        },
      ].slice(-50),
    );
    const handlers = {
      onLog: (stream: string, chunk: string) => {
        // 执行器的日志帧按行发送，帧里不带换行符；终端是 <pre> 拼接展示，
        // 这里补回换行，否则实时输出会连成一行。
        const line = chunk.endsWith("\n") ? chunk : `${chunk}\n`;
        setEntries((current) =>
          current.map((entry) => {
            if (entry.id !== pendingId) return entry;
            if (stream === "stderr") return {...entry, stderr: entry.stderr + line};
            return {...entry, stdout: entry.stdout + line};
          }),
        );
      },
    };
    try {
      if (mode === "session") {
        // 没有会话就先建一个——会话模式不该悄悄退回单次执行。
        const active = session ?? (await createSession());
        if (!active) {
          setEntries((current) => current.filter((entry) => entry.id !== pendingId));
          return;
        }
        let result: TerminalSessionCommandResult;
        try {
          result = await terminalSessionExecStream(
            active.id,
            text,
            timeoutSeconds,
            handlers,
            controller.signal,
          );
        } catch (error) {
          if (!(error instanceof ApiError) || (error.status !== 404 && error.status !== 405)) {
            throw error;
          }
          result = await api.terminalSessionExec(active.id, text, timeoutSeconds);
        }
        record(text, result, pendingId);
        setSession((current) =>
          current && current.id === active.id
            ? {...current, commands: current.commands + 1, cwd: result.cwd}
            : current,
        );
      } else {
        let result: TerminalCommandResult;
        try {
          result = await terminalExecStream(text, timeoutSeconds, handlers, controller.signal);
        } catch (error) {
          if (!(error instanceof ApiError) || (error.status !== 404 && error.status !== 405)) {
            throw error;
          }
          result = await api.terminalExec(text, timeoutSeconds);
        }
        record(text, result, pendingId);
      }
      setCommand("");
      draft.current = "";
    } catch (error) {
      if (controller.signal.aborted) {
        setEntries((current) =>
          current.map((entry) => (entry.id === pendingId ? {...entry, status: "cancelled"} : entry)),
        );
        return;
      }
      setEntries((current) =>
        current.map((entry) => (entry.id === pendingId ? {...entry, status: "failed"} : entry)),
      );
      handle(error);
      // 只有 404 才说明会话被服务端回收了；422（命令被拒）不该把会话丢掉。
      if (mode === "session" && error instanceof ApiError && error.status === 404) dropSession();
    } finally {
      if (abortRef.current === controller) abortRef.current = null;
      setBusy(false);
    }
  }

  function run() {
    return executeCommand(command.trim());
  }

  /** ↑ / ↓ 翻命令历史：第一次按 ↑ 记住当前草稿，翻到底再按 ↓ 还原。 */
  function recall(direction: "up" | "down") {
    if (history.length === 0) return;
    if (direction === "up") {
      if (historyIndex === -1) draft.current = command;
      const next = historyIndex === -1 ? history.length - 1 : Math.max(0, historyIndex - 1);
      setHistoryIndex(next);
      setCommand(history[next]);
      return;
    }
    if (historyIndex === -1) return;
    const next = historyIndex + 1;
    if (next >= history.length) {
      setHistoryIndex(-1);
      setCommand(draft.current);
    } else {
      setHistoryIndex(next);
      setCommand(history[next]);
    }
  }

  function fill(value: string) {
    setCommand(value);
    setHistoryIndex(-1);
    inputRef.current?.focus();
  }

  const remaining = useMemo(() => {
    if (!session) return null;
    const seconds = Math.max(
      0,
      Math.min(
        Math.floor((session.expires_at * 1000 - clock) / 1000),
        Math.floor((session.idle_expires_at * 1000 - clock) / 1000),
      ),
    );
    return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
  }, [session, clock]);

  const cwd =
    mode === "session" ? (session?.cwd ? `/${session.cwd}` : "/") : backend === "host" ? "~" : "/workspace";
  const prompt = mode === "session" ? `${cwd} $` : "$";
  const modeHint =
    mode === "session"
      ? backend === "host"
        ? t("命令共享同一个宿主临时目录；会话到期或关闭后回收。")
        : t("命令共享同一个临时工作区；会话到期或关闭后回收。")
      : backend === "host"
        ? t("每条命令都在宿主的一个临时目录里执行，跑完即删。")
        : t("每条命令都在一个干净容器里执行，互不影响。");

  const availableCommands = useMemo(() => {
    if (mode !== "session" || catalog.some((item) => item.name === "cd")) return catalog;
    return [...catalog, {name: "cd", description: t("切换会话工作目录")}];
  }, [catalog, mode, t]);

  const examples = useMemo(() => {
    const names = new Set(availableCommands.map((item) => item.name));
    return ["pwd", "ls -la", "cat README.md"].filter((sample) => names.has(sample.split(" ")[0]));
  }, [availableCommands]);

  function completeCommand(): boolean {
    const prefix = command.trim();
    if (!prefix || /\s/.test(prefix)) return false;
    const matches = availableCommands
      .map((item) => item.name)
      .filter((name) => name.startsWith(prefix))
      .sort();
    if (matches.length === 0) return false;
    const next = matches.find((name) => name !== prefix) ?? matches[0];
    setCommand(`${next} `);
    setHistoryIndex(-1);
    return true;
  }

  const timeoutOptions = useMemo(() => {
    const values = [1, 2, 5, 10].filter((value) => value <= maxTimeout);
    if (maxTimeout >= 0.5 && !values.includes(maxTimeout)) values.push(maxTimeout);
    return [...new Set(values)]
      .sort((left, right) => left - right)
      .map((value) => ({value, label: `${value}s`}));
  }, [maxTimeout]);

  const logText = useMemo(
    () =>
      entries
        .map((entry) => {
          const parts = [`$ ${entry.command}`];
          if (entry.stdout) parts.push(entry.stdout);
          if (entry.stderr) parts.push(`[stderr]\n${entry.stderr}`);
          return parts.join("\n");
        })
        .join("\n\n"),
    [entries],
  );

  async function openSessionFiles() {
    if (!session) return;
    setFilesOpen(true);
    setFilesLoading(true);
    setFiles([]);
    try {
      const body = await api.terminalSessionFiles(session.id);
      setFiles(body.files);
    } catch (error) {
      handle(error);
    } finally {
      setFilesLoading(false);
    }
  }

  function exportLog() {
    const blob = new Blob([logText || "\n"], {type: "text/plain;charset=utf-8"});
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `terminal-${new Date().toISOString().replace(/[:.]/g, "-")}.txt`;
    link.click();
    URL.revokeObjectURL(url);
  }

  function selectMode(next: Mode) {
    if (next === mode) return;
    historyRequest.current += 1;
    setHistoryLoading(false);
    setMode(next);
    if (next === "session" && session) {
      void loadSessionHistory(session.id);
    } else {
      setEntries([]);
    }
  }

  return (
    <div className="workspace-page terminal-page">
      <header className="terminal-head">
        <div className="terminal-head-main">
          <span className="terminal-head-icon" aria-hidden="true">
            <ShieldCheck size={18} strokeWidth={1.75} />
          </span>
          <div className="terminal-head-copy">
            <h2>{t("受控命令控制台")}</h2>
            <p>
              {t("不是任意 shell：只放行白名单命令，逐条审计。")}
              <span className="terminal-head-sep" aria-hidden="true">
                ·
              </span>
              {modeHint}
            </p>
          </div>
        </div>
        <fieldset className="terminal-mode" aria-label={t("执行模式")}>
          <UnstyledButton
            type="button"
            className={`terminal-mode-button${mode === "once" ? " is-active" : ""}`}
            aria-pressed={mode === "once"}
            disabled={busy}
            onClick={() => selectMode("once")}
          >
            {t("单次执行")}
          </UnstyledButton>
          <Tooltip title={sessionsEnabled ? undefined : t("服务端未开启终端会话")}>
            <UnstyledButton
              type="button"
              className={`terminal-mode-button${mode === "session" ? " is-active" : ""}`}
              aria-pressed={mode === "session"}
              disabled={!sessionsEnabled || busy}
              onClick={() => selectMode("session")}
            >
              {t("终端会话")}
            </UnstyledButton>
          </Tooltip>
        </fieldset>
      </header>

      {!canWrite && <Alert type="info" showIcon message={t("当前角色只读，终端命令只能查看不能执行。")} />}

      {backend === "host" && (
        <div className="terminal-host-mode" role="status">
          <TriangleAlert size={15} aria-hidden="true" />
          <p>
            <strong>{t("宿主直跑模式（非隔离）")}</strong>
            <span>
              {t("命令以当前用户身份在宿主上执行，没有容器与网络隔离；只能访问工作区内的相对路径。")}
            </span>
          </p>
        </div>
      )}

      {mode === "session" && (
        <div className="terminal-sessionbar">
          <Button
            size="small"
            icon={<Plus size={14} />}
            loading={creating}
            disabled={creating || busy || !canWrite}
            onClick={() => void createSession()}
          >
            {t("新建终端会话")}
          </Button>
          <Select
            size="small"
            className="terminal-session-select"
            allowClear
            disabled={busy}
            placeholder={t("选择终端会话")}
            aria-label={t("选择终端会话")}
            value={session?.id}
            options={sessions.map((item) => ({
              value: item.id,
              label: `${item.id} · ${item.cwd || "/"} · ${item.commands} · ${fileSize(item.workspace_bytes)}`,
            }))}
            onChange={(value) => {
              const next = sessions.find((item) => item.id === value) ?? null;
              setSession(next);
              if (next) {
                void loadSessionHistory(next.id);
              } else {
                historyRequest.current += 1;
                setEntries([]);
                setHistoryLoading(false);
              }
            }}
          />
          {session && (
            <Button
              size="small"
              type="text"
              danger
              icon={<X size={14} />}
              disabled={!canWrite || busy}
              onClick={() => void closeSession(session.id)}
            >
              {t("关闭终端会话")}
            </Button>
          )}
          {remaining && (
            <Tag color={remaining.startsWith("0:") ? "error" : "success"}>
              {t("剩余时间")} {remaining}
            </Tag>
          )}
          {!session && <span className="terminal-session-hint">{t("执行命令时会自动创建一个会话")}</span>}
        </div>
      )}

      <section className="terminal-window" aria-label={t("终端输出")}>
        <div className="terminal-bar">
          <span className="terminal-dots" aria-hidden="true">
            <i />
            <i />
            <i />
          </span>
          <span className="terminal-bar-title">
            <TerminalSquare size={13} aria-hidden="true" />
            {t("受控终端")}
          </span>
          <Tooltip title={cwd}>
            <span className="terminal-bar-path">{cwd}</span>
          </Tooltip>
          <span className="terminal-bar-actions">
            <span className="terminal-timeout-label">{t("超时")}</span>
            <Select
              size="small"
              className="terminal-timeout"
              aria-label={t("单条命令超时时间")}
              value={timeoutSeconds}
              options={timeoutOptions}
              disabled={!canWrite || busy}
              onChange={(value) => setTimeoutSeconds(Number(value))}
            />
            {session && (
              <Button
                type="text"
                size="small"
                icon={<FolderOpen size={14} />}
                onClick={() => void openSessionFiles()}
              >
                {t("文件")}
              </Button>
            )}
            <CopyButton
              value={logText}
              label={t("复制输出")}
              size="small"
              disabled={entries.length === 0}
              onError={handle}
            />
            <Button
              type="text"
              size="small"
              icon={<Download size={14} />}
              disabled={entries.length === 0}
              onClick={exportLog}
            >
              {t("导出")}
            </Button>
            <span className="terminal-readonly">{t("只读工作区")}</span>
            <Button
              type="text"
              size="small"
              icon={<Eraser size={14} />}
              disabled={entries.length === 0}
              onClick={() => setEntries([])}
            >
              {t("清空")}
            </Button>
          </span>
        </div>

        <div className="terminal-shell" role="log" aria-live="polite">
          {entries.length === 0 && (
            <div className="terminal-empty">
              <span className="terminal-empty-icon" aria-hidden="true">
                <TerminalSquare size={22} strokeWidth={1.6} />
              </span>
              <p className="terminal-empty-title">{t("还没有执行命令")}</p>
              <p className="terminal-empty-note">{t("从下方可用命令里挑一条，或直接输入后按 Enter。")}</p>
              {examples.length > 0 && (
                <div className="terminal-empty-examples">
                  {examples.map((sample) => (
                    <UnstyledButton
                      key={sample}
                      type="button"
                      className="terminal-sample"
                      disabled={!canWrite}
                      onClick={() => fill(sample)}
                    >
                      {sample}
                    </UnstyledButton>
                  ))}
                </div>
              )}
            </div>
          )}
          {entries.map((entry) => (
            <div key={entry.id} className="terminal-entry">
              <div className="terminal-line">
                <span className="terminal-prompt">{prompt}</span>
                <code className="terminal-command-text">{entry.command}</code>
                <span className="terminal-entry-meta">
                  <Tag
                    color={
                      entry.status === "running"
                        ? "processing"
                        : entry.status === "failed"
                          ? "error"
                          : entry.status === "cancelled"
                            ? "default"
                            : entry.exitCode === 0
                              ? "success"
                              : "error"
                    }
                  >
                    {entry.status === "running"
                      ? t("执行中")
                      : entry.status === "cancelled"
                        ? t("已取消")
                        : entry.status === "failed" && entry.exitCode === null
                          ? t("失败")
                          : entry.exitCode === null
                            ? entry.status
                            : `exit ${entry.exitCode}`}
                  </Tag>
                  {entry.status !== "running" && <span className="muted">{entry.durationMs} ms</span>}
                  <Button
                    size="small"
                    type="text"
                    icon={<RotateCcw size={13} />}
                    disabled={busy || historyLoading || !canWrite}
                    onClick={() => void executeCommand(entry.command)}
                  >
                    {t("重跑")}
                  </Button>
                </span>
              </div>
              {entry.stdout && <pre className="terminal-out">{entry.stdout}</pre>}
              {entry.stderr && <pre className="terminal-err">{entry.stderr}</pre>}
              {entry.truncated && <p className="terminal-truncated">{t("输出已截断")}</p>}
            </div>
          ))}
          <div ref={endRef} />
        </div>

        <div className="terminal-input">
          <span className="terminal-prompt terminal-input-prompt" aria-hidden="true">
            {prompt}
          </span>
          <input
            ref={inputRef}
            className="terminal-command"
            value={command}
            disabled={busy || historyLoading || !canWrite}
            maxLength={maxChars}
            spellCheck={false}
            autoComplete="off"
            aria-label={t("输入白名单命令")}
            placeholder={t("输入白名单命令，Enter 执行")}
            title={t("按 Tab 补全命令名")}
            onChange={(event) => {
              setCommand(event.target.value);
              setHistoryIndex(-1);
            }}
            onKeyDown={(event) => {
              if (event.key === "ArrowUp" || event.key === "ArrowDown") {
                if (history.length === 0) return;
                event.preventDefault();
                recall(event.key === "ArrowUp" ? "up" : "down");
                return;
              }
              if (event.key === "Tab" && !event.shiftKey) {
                if (completeCommand()) event.preventDefault();
                return;
              }
              if (event.key === "Enter" && !event.nativeEvent.isComposing) void run();
            }}
          />
          <kbd className="terminal-kbd">Enter</kbd>
          {busy && (
            <Button type="text" danger icon={<X size={15} />} onClick={() => abortRef.current?.abort()}>
              {t("停止")}
            </Button>
          )}
          <Button
            type="primary"
            loading={busy}
            disabled={!canWrite || historyLoading}
            icon={<CornerDownLeft size={15} />}
            onClick={() => void run()}
          >
            {t("执行")}
          </Button>
        </div>
      </section>

      <section className="terminal-catalog" aria-label={t("可用命令")}>
        <div className="terminal-catalog-head">
          <span>{t("可用命令")}</span>
          <span className="terminal-catalog-count">{availableCommands.length}</span>
          <span className="terminal-catalog-hint">{t("点击填入，可继续加参数")}</span>
        </div>
        <div className="terminal-chips">
          {availableCommands.map((item) => (
            <Tooltip
              key={item.name}
              title={
                <>
                  <span>{item.description || item.name}</span>
                  {COMMAND_EXAMPLES[item.name] && (
                    <>
                      <br />
                      <code>{COMMAND_EXAMPLES[item.name]}</code>
                    </>
                  )}
                </>
              }
            >
              <UnstyledButton
                type="button"
                className="terminal-chip"
                disabled={!canWrite}
                onClick={() => fill(`${item.name} `)}
              >
                {item.name}
              </UnstyledButton>
            </Tooltip>
          ))}
        </div>
      </section>

      <p className="terminal-foot">
        <Info size={13} aria-hidden="true" />
        <span>
          {mode === "session"
            ? backend === "host"
              ? t("会话工作区是宿主上的临时目录，关掉会话即回收；命令以当前用户身份执行。")
              : t("会话工作区在服务端临时目录里，关掉会话即回收；宿主机其它目录不会被挂载。")
            : backend === "host"
              ? t("非隔离模式：宿主的身份、网络与环境对命令可见，只建议在个人开发机上开启。")
              : t("工作区为只读；需要写文件请用产物/执行器工具，而不是终端。")}
        </span>
      </p>

      <Modal
        open={filesOpen}
        title={t("会话文件")}
        width={720}
        footer={null}
        onCancel={() => setFilesOpen(false)}
      >
        {filesLoading ? (
          <div className="terminal-files-loading">
            <Spin />
          </div>
        ) : files.length === 0 ? (
          <p className="terminal-files-empty">{t("会话工作区暂无文件")}</p>
        ) : (
          <div className="terminal-files">
            {files.map((item) => (
              <div key={item.path} className="terminal-file-row">
                <Tag>{item.is_dir ? t("目录") : t("文件")}</Tag>
                <code className="terminal-file-path">{item.path}</code>
                <span className="terminal-file-size">{item.is_dir ? "—" : fileSize(item.size)}</span>
              </div>
            ))}
          </div>
        )}
      </Modal>
    </div>
  );
}
