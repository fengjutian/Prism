import {useEffect, useRef, useState} from "react";
import {Alert, Button, Card, Inline, Input, Modal, Select, Tag} from "@prism/ui";
import {request} from "../../client/transport";
import {usePreferences} from "../../preferences/Preferences";
import {usePolling} from "@shared/hooks/usePolling";
import type {Team} from "../../types";
import {watchTeam} from "./teamStream";

type Session = {id: string; title: string; updated: string};
type Preferences = {workspace: "managed" | "desktop" | "docker"; memory: string; offline: boolean};
type Board = {
  desktop?: boolean;
  docker?: boolean;
  prompt?: string;
  id?: string;
  status: string;
  answer?: string;
  error?: string;
  files: string[];
  members: {
    id: string;
    name: string;
    role: string;
    status: string;
    task: string;
    answer: string;
    error?: string;
  }[];
  review?: {accept: boolean; note: string};
};
const labels: Record<string, string> = {
  queued: "排队中",
  interrupted: "等待恢复",
  pending: "准备中",
  running: "执行中",
  succeeded: "已返回",
  failed: "失败",
  cancelled: "已停止",
  waiting_approval: "等待审批",
};

function TeamCapabilities({team}: {team: Team}) {
  const {t} = usePreferences();
  const [access, setAccess] = useState<Record<string, string[]>>();
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let live = true;
    request<{access: Record<string, string[]>}>(`/teams/${encodeURIComponent(team.id)}/readiness`)
      .then((data) => {
        if (live) setAccess(data.access);
      })
      .catch(() => {
        if (live) setFailed(true);
      });
    return () => {
      live = false;
    };
  }, [team.id]);
  if (failed) return <Alert type="warning" message={t("工具检查失败")} />;
  if (!access) return null;
  const host = access[team.supervisor_agent_id] ?? [];
  const people = [{agent_id: team.supervisor_agent_id, name: team.supervisor_name}, ...team.members];
  const writers = people.filter((m) => access[m.agent_id]?.includes("workspace.managed_write"));
  return (
    <div>
      {!host.includes("spawn_subagent") && !host.includes("spawn_subagents") ? (
        <Alert
          type="warning"
          message={t("协调者没有派工权限，仅能独立回复。请检查派工工具的绑定、授权和目录隔离设置。")}
        />
      ) : (
        <Tag>{host.includes("spawn_subagents") ? t("可并行派工") : t("可单独派工")}</Tag>
      )}
      <span>
        {t("共享文件写入")} · {writers.map((m) => m.name).join("、") || t("未授权")}
      </span>
      {writers.length > 0 && !host.includes("workspace.managed_read") && (
        <Alert type="warning" message={t("协调者缺少共享文件读取权限")} />
      )}
    </div>
  );
}

function TeamWorkspace({path, onError}: {path: string; onError: (error: unknown) => void}) {
  const {t} = usePreferences();
  const [listing, setListing] = useState<{backend: string; files: string[]; truncated: boolean}>();
  const [file, setFile] = useState<{path: string; text?: string; binary?: boolean; truncated?: boolean}>();
  const [loading, setLoading] = useState(false);
  async function load(name?: string) {
    setLoading(true);
    try {
      if (name)
        setFile(
          await request<{path: string; text: string}>(`${path}/files?path=${encodeURIComponent(name)}`),
        );
      else {
        setFile(undefined);
        setListing(await request<{backend: string; files: string[]; truncated: boolean}>(`${path}/files`));
      }
    } catch (error) {
      onError(error);
    } finally {
      setLoading(false);
    }
  }
  return (
    <div>
      <Button size="small" loading={loading} onClick={() => void load()}>
        {listing ? t("刷新共享文件") : t("查看共享工作区")}
      </Button>
      {listing && (
        <Card size="small" title={`${t("共享工作区")} · ${listing.backend}`}>
          {!listing.files.length && t("暂无共享文件")}
          <div style={{maxHeight: 160, overflow: "auto"}}>
            {listing.files.map((name) => (
              <div key={name}>
                <Button disabled={loading} size="small" onClick={() => void load(name)}>
                  {name}
                </Button>
              </div>
            ))}
          </div>
          {listing.truncated && t("仅显示前 500 个文件")}
          {file && (
            <>
              <strong>{file.path}</strong>
              {file.binary ? (
                <div>{t("二进制文件，请通过产物下载。")}</div>
              ) : (
                <pre style={{maxHeight: 260, overflow: "auto", whiteSpace: "pre-wrap"}}>{file.text}</pre>
              )}
              {file.truncated && t("仅预览前 256 KiB")}
            </>
          )}
        </Card>
      )}
    </div>
  );
}

export function TeamBoard({
  team,
  close,
  onError,
}: {
  team: Team;
  close: () => void;
  onError: (error: unknown) => void;
}) {
  const {t} = usePreferences();
  const base = `/teams/${encodeURIComponent(team.id)}/sessions`;
  const [sessions, setSessions] = useState<Session[]>([]);
  const [id, setId] = useState("");
  const [board, setBoard] = useState<Board>();
  const [prompt, setPrompt] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [revision, refresh] = useState(0);
  const [prefs, setPrefs] = useState<Preferences>({workspace: "managed", memory: "", offline: false});
  const [editing, setEditing] = useState(false);
  const [memoryDraft, setMemoryDraft] = useState("");
  const settingsPath = `/teams/${encodeURIComponent(team.id)}/preferences`;
  useEffect(() => {
    let live = true;
    request<Preferences>(settingsPath)
      .then((data) => {
        if (live && data.workspace) setPrefs(data);
      })
      .catch((e) => {
        if (live) onError(e);
      });
    return () => {
      live = false;
    };
  }, [settingsPath, onError]);
  const path = `${base}/${encodeURIComponent(id)}`;
  const controller = useRef(new AbortController());
  const boardError = useRef(false);
  useEffect(() => {
    let live = true;
    request<Session[]>(`${base}?refresh=${revision}`)
      .then((items) => {
        if (live) setSessions(items);
      })
      .catch((error) => {
        if (live) onError(error);
      });
    return () => {
      live = false;
    };
  }, [base, revision, onError]);
  // biome-ignore lint/correctness/useExhaustiveDependencies: abort an in-flight stream when the board path changes.
  useEffect(() => {
    const current = new AbortController();
    controller.current = current;
    return () => current.abort();
  }, [path]);
  const boardActive =
    Boolean(id) &&
    (busy || !board || ["running", "queued", "interrupted", "waiting_approval"].includes(board.status));
  const refreshBoard = usePolling(
    async () => {
      if (!id) return;
      const signal = controller.current.signal;
      try {
        const snapshot = await request<Board>(`${path}?refresh=${revision}`);
        if (signal.aborted) return;
        setBoard(snapshot);
        boardError.current = false;
        let status = snapshot.status;
        if (["running", "queued", "interrupted"].includes(status)) {
          try {
            await watchTeam<Board>(path, signal, (current) => {
              if (!signal.aborted) {
                status = current.status;
                setBoard(current);
              }
            });
          } catch {
            // Reconnect from a fresh authorized snapshot if the stream breaks.
          }
        }
      } catch (error) {
        if (!signal.aborted && !boardError.current) {
          boardError.current = true;
          onError(error);
        }
      }
    },
    2000,
    boardActive,
    false,
  );
  // biome-ignore lint/correctness/useExhaustiveDependencies: reload immediately when the team, run state or manual refresh changes.
  useEffect(() => {
    void refreshBoard();
  }, [id, path, busy, revision, onError, refreshBoard]);
  async function runTeam(text: string) {
    if (!text.trim() || busy) return;
    setBusy(true);
    try {
      const suffix = prefs.workspace === "managed" ? "" : `?${prefs.workspace}=true`;
      const session = id || (await request<{id: string}>(base + suffix, {method: "POST"})).id;
      setId(session);
      await request(`${base}/${encodeURIComponent(session)}/dispatch`, {
        method: "POST",
        body: JSON.stringify({message: text.trim()}),
      });
      setPrompt("");
      setNote("");
    } catch (error) {
      onError(error);
    } finally {
      setBusy(false);
      refresh((v) => v + 1);
    }
  }
  async function review(accept: boolean) {
    if (!board?.id || busy) return;
    setBusy(true);
    try {
      const review = await request<{memory_saved?: boolean}>(`${path}/review`, {
        method: "POST",
        body: JSON.stringify({run_id: board.id, accept, note}),
      });
      if (review.memory_saved) setPrefs(await request<Preferences>(settingsPath));
      if (!accept) setPrompt(`${t("请根据以下验收意见修改，并重新交付。")}\n${note}`);
      setNote("");
    } catch (error) {
      onError(error);
    } finally {
      setBusy(false);
      refresh((v) => v + 1);
    }
  }
  const locked =
    busy || ["queued", "running", "interrupted", "waiting_approval"].includes(board?.status ?? "");
  const options = sessions.map((s) => ({
    value: s.id,
    label: `${s.title} · ${new Date(s.updated).toLocaleString()}`,
  }));
  if (id && !sessions.some((s) => s.id === id)) options.unshift({value: id, label: t("当前协作")});
  return (
    <Modal open title={t("与「{0}」协作", team.name)} onCancel={close} width={760} footer={null}>
      <div style={{display: "grid", gap: 12}}>
        <Inline>
          <Select
            style={{width: 340}}
            disabled={busy}
            value={id || "new"}
            options={[{value: "new", label: t("新建协作")}, ...options]}
            onChange={(value) => {
              setId(value === "new" ? "" : String(value));
              setBoard(undefined);
              setPrompt("");
              setNote("");
            }}
          />
          <Button disabled={!id || busy} onClick={() => refresh((v) => v + 1)}>
            {t("刷新")}
          </Button>
        </Inline>
        <div>
          {t("协调者")} · {team.supervisor_name}　{t("成员")} · {team.members.map((m) => m.name).join("、")}
        </div>
        <Inline>
          <Button
            disabled={busy}
            onClick={() => {
              setMemoryDraft(prefs.memory);
              setEditing(!editing);
            }}
          >
            {t("工作区设置与团队记忆")}
          </Button>
          {prefs.memory && <Tag>{t("已启用团队记忆")}</Tag>}
        </Inline>
        {editing && (
          <Card size="small" title={t("团队记忆 · 仅当前凭据和团队共享")}>
            <Input.TextArea
              rows={3}
              value={memoryDraft}
              disabled={busy}
              maxLength={4000}
              placeholder={t("记录项目约定和协作经验。请勿填写密钥。清空并保存可删除记忆。")}
              onChange={(e) => setMemoryDraft(e.target.value)}
            />
            <Button
              disabled={busy}
              onClick={async () => {
                setBusy(true);
                try {
                  setPrefs(
                    await request<Preferences>(settingsPath, {
                      method: "PUT",
                      body: JSON.stringify({workspace: prefs.workspace, memory: memoryDraft}),
                    }),
                  );
                  setEditing(false);
                } catch (e) {
                  onError(e);
                } finally {
                  setBusy(false);
                }
              }}
            >
              {t("保存记忆和默认工作区")}
            </Button>
          </Card>
        )}
        {(!id || editing) && (
          <Inline>
            <span>{t("共享工作区")}</span>
            <Select
              disabled={busy}
              style={{width: 220}}
              value={prefs.workspace}
              onChange={(v) => setPrefs({...prefs, workspace: v as Preferences["workspace"]})}
              options={[
                {value: "managed", label: t("会话托管空间")},
                {value: "desktop", label: t("已授权的桌面目录")},
                {value: "docker", label: t("持久化 Docker 项目")},
              ]}
            />
            {prefs.workspace === "desktop" && (
              <span>{t("所有成员须已授权同一目录，写入会直接修改本机文件。")}</span>
            )}
            {prefs.workspace === "docker" && (
              <span>
                {prefs.offline
                  ? t("成功执行后保存项目文件，最多 32 MiB。")
                  : t("请先启用离线 Docker 或 gVisor 执行器。")}
              </span>
            )}
            {id && <span>{t("工作区修改仅用于新会话")}</span>}
          </Inline>
        )}
        {board?.id && (
          <Tag>
            {board.docker
              ? t("持久化 Docker 项目")
              : board.desktop
                ? t("已授权的桌面目录")
                : t("会话托管空间")}
          </Tag>
        )}
        <TeamCapabilities team={team} />
        {board?.id && <TeamWorkspace key={board.id} path={path} onError={onError} />}
        {board && (
          <>
            <Inline>
              <Tag>{t(labels[board.status] ?? board.status)}</Tag>
              {board.error}
              {board.status === "succeeded" && !board.members.length && t("本轮没有成员执行记录")}
              {board.review ? (
                <Tag>{board.review.accept ? t("已验收") : t("已退回")}</Tag>
              ) : (
                board.status === "succeeded" && t("等待验收")
              )}
            </Inline>
            {board.prompt && (
              <div
                style={{
                  justifySelf: "end",
                  background: "rgba(0,130,210,.11)",
                  maxWidth: "85%",
                  padding: 12,
                  borderRadius: 12,
                  whiteSpace: "pre-wrap",
                  overflowWrap: "anywhere",
                }}
              >
                {board.prompt}
              </div>
            )}
            {board.members.map((m) => (
              <div
                key={m.id}
                style={{
                  justifySelf: "start",
                  maxWidth: "90%",
                  minWidth: 220,
                  padding: 12,
                  borderRadius: 12,
                  background: "rgba(130,145,160,.12)",
                  overflowWrap: "anywhere",
                }}
              >
                <strong>
                  {m.name} · {m.role || t("成员")}
                </strong>{" "}
                <Tag>{t(labels[m.status] ?? m.status)}</Tag> {m.task} {m.error}
                {m.answer && (
                  <div style={{whiteSpace: "pre-wrap", maxHeight: 180, overflow: "auto"}}>{m.answer}</div>
                )}
              </div>
            ))}
            {board.files.length > 0 && (
              <Card size="small" title={t("本轮共享文件")}>
                {board.files.map((f) => (
                  <div key={f}>{f}</div>
                ))}
              </Card>
            )}
            {board.answer && (
              <Card size="small" title={t("协调者回复")}>
                <div style={{whiteSpace: "pre-wrap", maxHeight: 280, overflow: "auto"}}>{board.answer}</div>
              </Card>
            )}
            {board.review?.note && (
              <div>
                {t("验收意见")} · {board.review.note}
              </div>
            )}
            {board.status === "succeeded" && board.answer && !board.review && !locked && (
              <>
                <small>
                  {t("通过验收后，参与角色、交付路径和验收意见摘要将写入团队记忆。请勿填写敏感信息。")}
                </small>
                <Input.TextArea
                  rows={2}
                  maxLength={2000}
                  value={note}
                  onChange={(e) => setNote(e.target.value)}
                  placeholder={t("验收意见")}
                />
                <Inline>
                  <Button
                    disabled={board.members.some((m) => m.status !== "succeeded")}
                    onClick={() => void review(true)}
                  >
                    {t("通过验收")}
                  </Button>
                  <Button disabled={!note.trim()} onClick={() => void review(false)}>
                    {t("退回修改")}
                  </Button>
                </Inline>
              </>
            )}
            {board.review && !board.review.accept && !prompt && (
              <Button
                onClick={() =>
                  setPrompt(`${t("请根据以下验收意见修改，并重新交付。")}\n${board.review?.note}`)
                }
              >
                {t("载入修改意见")}
              </Button>
            )}
          </>
        )}
        {board?.status === "waiting_approval" && <Alert type="info" message={t("等待审批")} />}
        <Input.TextArea
          rows={4}
          value={prompt}
          disabled={busy}
          maxLength={20000}
          onChange={(e) => setPrompt(e.target.value)}
          placeholder={t("描述任务、成员分工和验收条件")}
        />
        <Inline>
          <Button
            type="primary"
            loading={busy}
            disabled={locked || !prompt.trim() || (!id && prefs.workspace === "docker" && !prefs.offline)}
            onClick={() => void runTeam(prompt)}
          >
            {id ? t("继续协作") : t("发起协作")}
          </Button>
        </Inline>
      </div>
    </Modal>
  );
}
