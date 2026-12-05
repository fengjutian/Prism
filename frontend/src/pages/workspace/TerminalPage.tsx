import {useCallback, useEffect, useMemo, useRef, useState} from "react";
import {Alert, Button, Input, Select, Space, Switch, Tag, Typography} from "../../shared/ui/kit";
import {TerminalSquare} from "lucide-react";
import {api, ApiError} from "../../api";
import {usePreferences} from "../../preferences/Preferences";
import {useUi} from "../../stores/ui";
import type {TerminalSession} from "../../types";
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

type Mode = "once" | "session";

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
  const [catalog, setCatalog] = useState<string[]>([]);
  const [sessionsEnabled, setSessionsEnabled] = useState(false);
  const [mode, setMode] = useState<Mode>("once");
  const [sessions, setSessions] = useState<TerminalSession[]>([]);
  const [session, setSession] = useState<TerminalSession | null>(null);
  const [command, setCommand] = useState("");
  const [entries, setEntries] = useState<Entry[]>([]);
  const [busy, setBusy] = useState(false);
  const [clock, setClock] = useState(() => Date.now());
  const endRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    void api
      .terminalCommands()
      .then((value) => {
        setCatalog(value.allowed_commands);
        setSessionsEnabled(value.sessions_enabled);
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

  const refreshSessions = useCallback(async () => {
    try {
      const body = await api.terminalSessions();
      setSessions(body.sessions);
    } catch (error) {
      handle(error);
    }
  }, [handle]);

  const createSession = useCallback(async () => {
    try {
      const created = await api.terminalCreateSession();
      setSession(created);
      setSessions((current) => [created, ...current.filter((item) => item.id !== created.id)]);
      return created;
    } catch (error) {
      handle(error);
      return null;
    }
  }, [handle]);

  const closeSession = useCallback(
    async (id: string) => {
      setBusy(true);
      try {
        await api.terminalCloseSession(id);
        setSession((current) => (current?.id === id ? null : current));
        await refreshSessions();
      } catch (error) {
        handle(error);
      } finally {
        setBusy(false);
      }
    },
    [handle, refreshSessions],
  );

  // 切到会话模式时先拉一次会话列表（没有会话就建一个）。
  useEffect(() => {
    if (mode !== "session") return;
    void refreshSessions();
  }, [mode, refreshSessions]);

  // 会话被服务端回收后，本地持有的句柄就失效了：执行报 404 时清掉。
  const dropSession = useCallback(() => {
    setSession(null);
    void refreshSessions();
  }, [refreshSessions]);

  async function run() {
    const text = command.trim();
    if (!text || busy) return;
    setBusy(true);
    try {
      if (mode === "session") {
        // 没有会话就先建一个——会话模式不该悄悄退回单次执行。
        const active = session ?? (await createSession());
        if (!active) return;
        const result = await api.terminalSessionExec(active.id, text);
        setEntries((current) =>
          [
            ...current,
            {
              id: Date.now(),
              command: text,
              stdout: result.stdout,
              stderr: result.stderr,
              status: result.status,
              exitCode: result.exit_code,
              durationMs: result.duration_ms,
              truncated: result.stdout_truncated || result.stderr_truncated,
            },
          ].slice(-50),
        );
        setSession((current) =>
          current && current.id === active.id
            ? {...current, commands: current.commands + 1, cwd: result.cwd}
            : current,
        );
      } else {
        const result = await api.terminalExec(text);
        setEntries((current) =>
          [
            ...current,
            {
              id: Date.now(),
              command: text,
              stdout: result.stdout,
              stderr: result.stderr,
              status: result.status,
              exitCode: result.exit_code,
              durationMs: result.duration_ms,
              truncated: result.stdout_truncated || result.stderr_truncated,
            },
          ].slice(-50),
        );
      }
      setCommand("");
    } catch (error) {
      handle(error);
      // 只有 404 才说明会话被服务端回收了；422（命令被拒）不该把会话丢掉。
      if (mode === "session" && error instanceof ApiError && error.status === 404) dropSession();
    } finally {
      setBusy(false);
    }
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

  const prompt = mode === "session" && session ? `${session.cwd || "/"} $` : "$";

  return (
    <div className="workspace-page terminal-page">
      <Alert
        type="info"
        showIcon
        message={t("这是受控命令控制台，不是任意 shell。")}
        description={
          mode === "session"
            ? t("会话模式：命令之间共享同一个工作区；会话有存活上限，关闭即回收。")
            : t("命令之间不保留工作区状态；每次执行都起一个干净容器，并写审计。")
        }
      />
      <div className="terminal-toolbar">
        <Space size={10} wrap align="center">
          <Switch
            checked={mode === "session"}
            disabled={!sessionsEnabled}
            checkedChildren={t("终端会话")}
            unCheckedChildren={t("单次执行")}
            onChange={(checked) => setMode(checked ? "session" : "once")}
          />
          {mode === "session" && (
            <>
              <Button
                size="small"
                loading={busy}
                onClick={() => {
                  setBusy(true);
                  void createSession().finally(() => setBusy(false));
                }}
              >
                {t("新建终端会话")}
              </Button>
              <Select
                size="small"
                style={{minWidth: 220}}
                allowClear
                placeholder={t("选择终端会话")}
                value={session?.id}
                options={sessions.map((item) => ({
                  value: item.id,
                  label: `${item.id} · ${item.cwd || "/"} · ${item.commands}`,
                }))}
                onChange={(value) => {
                  setSession(sessions.find((item) => item.id === value) ?? null);
                }}
              />
              {session && (
                <Button size="small" danger onClick={() => void closeSession(session.id)}>
                  {t("关闭终端会话")}
                </Button>
              )}
              {remaining && (
                <Tag color={remaining.startsWith("0:") ? "error" : "default"}>
                  {t("剩余时间")} {remaining}
                </Tag>
              )}
            </>
          )}
        </Space>
      </div>
      <div className="terminal-shell" role="log" aria-live="polite">
        {entries.length === 0 && <p className="muted">{t("试试 ls、cat README.md、grep -r todo .")}</p>}
        {entries.map((entry) => (
          <div key={entry.id} className="terminal-entry">
            <div className="terminal-line">
              <span className="terminal-prompt">{prompt}</span>
              <code>{entry.command}</code>
              <Tag color={entry.exitCode === 0 ? "success" : "error"}>
                {entry.exitCode === null ? entry.status : `exit ${entry.exitCode}`}
              </Tag>
              <span className="muted">{entry.durationMs} ms</span>
            </div>
            {entry.stdout && <pre className="terminal-out">{entry.stdout}</pre>}
            {entry.stderr && <pre className="terminal-err">{entry.stderr}</pre>}
            {entry.truncated && <div className="muted">{t("输出已截断")}</div>}
          </div>
        ))}
        <div ref={endRef} />
      </div>
      <div className="terminal-input">
        <span aria-hidden="true">
          <TerminalSquare size={16} />
        </span>
        <Input
          value={command}
          disabled={busy}
          placeholder={t("输入白名单命令，Enter 执行")}
          onChange={(event) => setCommand(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.nativeEvent.isComposing) void run();
          }}
        />
        <Button type="primary" loading={busy} onClick={() => void run()}>
          {t("执行")}
        </Button>
      </div>
      <Space wrap size={[6, 6]} className="terminal-catalog">
        {catalog.map((name) => (
          <button key={name} type="button" className="terminal-chip" onClick={() => setCommand(name + " ")}>
            {name}
          </button>
        ))}
      </Space>
      <Typography.Paragraph type="secondary" style={{marginTop: 10}}>
        {mode === "session"
          ? t("会话工作区在服务端临时目录里，关掉会话即回收；宿主机其它目录不会被挂载。")
          : t("工作区为只读；需要写文件请用产物/执行器工具，而不是终端。")}
      </Typography.Paragraph>
    </div>
  );
}
