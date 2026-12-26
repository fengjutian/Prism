import {UnstyledButton} from "@prism/ui";
import {useCallback, useEffect, useMemo, useRef, useState} from "react";
import {useNavigate} from "react-router-dom";
import {Button, Empty, Input, Select, Spin, Table, Tooltip} from "@prism/ui";
import type {TableColumnsType} from "@prism/ui";
import {Check, Copy, GitBranch, RefreshCw, Undo2, Upload} from "lucide-react";
import {api} from "../../api";
import type {GitCommit, GitRepository, GitStatus} from "../../types";
import {time} from "../../shared/format";
import {usePreferences} from "../../preferences/Preferences";
import {useAuth} from "../../stores/auth";
import {DiffView} from "./DiffView";
import "./git.css";

/** 状态里同一个文件可能出现两次（已暂存一份、未暂存一份），两份的行数各算各的。 */
interface ChangeEntry {
  /** `${staged ? "s" : "w"}:${path}`：同一个文件的两半是两个可选中的条目。 */
  key: string;
  path: string;
  status: string;
  staged: boolean;
  added: number | null;
  removed: number | null;
}

interface DiffState {
  key: string;
  path: string;
  body: string;
  truncated: boolean;
  error: string | null;
}

const STATUS_LETTER: Record<string, string> = {
  modified: "M",
  added: "A",
  deleted: "D",
  renamed: "R",
  copied: "C",
  typechange: "T",
  untracked: "U",
  conflicted: "!",
};

const HISTORY_STEP = 20;
const HISTORY_MAX = 200;

const pathOf = (key: string) => key.slice(key.indexOf(":") + 1);
/** 目录只留头尾两段：根目录和中间层对每个文件都一样，省略它们才能让文件名有地方站。 */
function dirOf(path: string): string {
  const parts = path.split("/");
  parts.pop();
  if (!parts.length) return "";
  if (parts.length <= 2) return `${parts.join("/")}/`;
  return `${parts[0]}/…/${parts[parts.length - 1]}/`;
}
const nameOf = (path: string) => (path.includes("/") ? path.slice(path.lastIndexOf("/") + 1) : path);

function errorText(err: unknown): string {
  if (err instanceof Error) return err.message;
  if (typeof err === "string") return err;
  return String(err);
}

const relativeFormatters = new Map<string, Intl.RelativeTimeFormat>();

/** 「3 分钟前」这类相对时间：比完整时间戳好扫读，完整值放 tooltip。 */
function timeAgo(iso: string, language: string): string {
  const then = new Date(iso).getTime();
  if (Number.isNaN(then)) return iso;
  const locale = language === "en" ? "en" : "zh-CN";
  let formatter = relativeFormatters.get(locale);
  if (!formatter) {
    formatter = new Intl.RelativeTimeFormat(locale, {numeric: "auto"});
    relativeFormatters.set(locale, formatter);
  }
  const seconds = Math.round((then - Date.now()) / 1000);
  const scale: [Intl.RelativeTimeFormatUnit, number][] = [
    ["year", 31_536_000],
    ["month", 2_592_000],
    ["day", 86_400],
    ["hour", 3_600],
    ["minute", 60],
  ];
  for (const [unit, size] of scale) {
    if (Math.abs(seconds) >= size) return formatter.format(Math.round(seconds / size), unit);
  }
  return formatter.format(seconds, "second");
}

export function GitPanel({onError}: {onError: (err: unknown) => void}) {
  const {t, language} = usePreferences();
  const me = useAuth((state) => state.me);
  const navigate = useNavigate();
  // 写操作要 invoke:tools：它们会真的改动别人的仓库。
  const canWrite = me?.permissions.includes("invoke:tools") ?? false;

  const [repos, setRepos] = useState<GitRepository[]>([]);
  const [closed, setClosed] = useState(false);
  const [repo, setRepo] = useState("");
  const [status, setStatus] = useState<GitStatus | null>(null);
  const [commits, setCommits] = useState<GitCommit[]>([]);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [selected, setSelected] = useState("");
  const [tab, setTab] = useState("changes");
  const [historyLimit, setHistoryLimit] = useState(HISTORY_STEP);
  const [diff, setDiff] = useState<DiffState | null>(null);
  const [copied, setCopied] = useState("");
  const copyTimer = useRef<number | null>(null);

  useEffect(() => {
    let stale = false;
    api
      .gitRepositories()
      .then((body) => {
        if (stale) return;
        setRepos(body.repositories);
        setRepo((current) => current || body.repositories[0]?.id || "");
      })
      .catch((error) => {
        if (stale) return;
        // 422 = 平台没开放 git 能力（没划仓库范围）。这是正常状态，不是故障。
        if ((error as {status?: number}).status === 422) setClosed(true);
        else onError(error);
      })
      .finally(() => {
        if (!stale) setLoading(false);
      });
    return () => {
      stale = true;
    };
  }, [onError]);

  useEffect(
    () => () => {
      if (copyTimer.current) window.clearTimeout(copyTimer.current);
    },
    [],
  );

  const reload = useCallback(async () => {
    if (!repo) return;
    try {
      const [next, log] = await Promise.all([api.gitStatus(repo), api.gitLog(repo, historyLimit)]);
      setStatus(next);
      setCommits(log.commits);
    } catch (err) {
      onError(err);
    }
  }, [repo, historyLimit, onError]);

  useEffect(() => {
    void reload();
  }, [reload]);

  const refresh = useCallback(async () => {
    setRefreshing(true);
    try {
      await reload();
    } finally {
      setRefreshing(false);
    }
  }, [reload]);

  /** 后端按「暂存 / 未暂存」各给一条，这里保持原样：两半的差异本来就不一样。 */
  const entries = useMemo<ChangeEntry[]>(
    () =>
      (status?.files ?? []).map((file) => ({
        key: `${file.staged ? "s" : "w"}:${file.path}`,
        path: file.path,
        status: file.status,
        staged: file.staged,
        added: file.added,
        removed: file.removed,
      })),
    [status],
  );
  const staged = useMemo(() => entries.filter((item) => item.staged), [entries]);
  const unstaged = useMemo(() => entries.filter((item) => !item.staged), [entries]);

  // 选中的文件被暂存 / 提交 / 刷新掉了，就顺着路径找它换到的那一半，找不到再退回第一个。
  useEffect(() => {
    if (!entries.length) {
      if (selected) setSelected("");
      return;
    }
    if (selected && entries.some((item) => item.key === selected)) return;
    const moved = selected ? entries.find((item) => item.path === pathOf(selected)) : undefined;
    setSelected((moved ?? unstaged[0] ?? entries[0]).key);
  }, [entries, selected, unstaged]);

  const selectedEntry = useMemo(
    () => entries.find((item) => item.key === selected) ?? null,
    [entries, selected],
  );

  useEffect(() => {
    if (!repo || !selectedEntry) {
      setDiff(null);
      return;
    }
    let stale = false;
    api
      .gitDiff(repo, selectedEntry.path, selectedEntry.staged)
      .then((body) => {
        if (stale) return;
        setDiff({
          key: selectedEntry.key,
          path: body.path,
          body: body.diff,
          truncated: body.truncated,
          error: null,
        });
      })
      .catch((err) => {
        if (stale) return;
        setDiff({
          key: selectedEntry.key,
          path: selectedEntry.path,
          body: "",
          truncated: false,
          error: t("读取差异失败：{0}", errorText(err)),
        });
      });
    return () => {
      stale = true;
    };
  }, [repo, selectedEntry, t]);

  const currentDiff = diff && selectedEntry && diff.key === selectedEntry.key ? diff : null;

  async function stage(paths: string[]) {
    if (!repo || !paths.length || busy) return;
    setBusy(true);
    try {
      await api.gitStage(repo, paths);
      await reload();
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  async function unstage(paths: string[]) {
    if (!repo || !paths.length || busy) return;
    setBusy(true);
    try {
      await api.gitUnstage(repo, paths);
      await reload();
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  async function commit() {
    if (!repo || !message.trim() || !staged.length || busy || !canWrite) return;
    setBusy(true);
    try {
      await api.gitCommit(repo, message.trim());
      setMessage("");
      await reload();
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  async function copyHash(hash: string) {
    try {
      await navigator.clipboard.writeText(hash);
      setCopied(hash);
      if (copyTimer.current) window.clearTimeout(copyTimer.current);
      copyTimer.current = window.setTimeout(() => setCopied(""), 1500);
    } catch {
      /* 剪贴板不可用（无权限 / 非安全上下文）：不打断操作，用户仍可手动选中。 */
    }
  }

  const commitColumns: TableColumnsType<GitCommit> = [
    {
      title: t("提交"),
      dataIndex: "short",
      key: "short",
      width: 118,
      render: (_value: string, item: GitCommit) => (
        <UnstyledButton
          type="button"
          className="git-hash"
          title={t("复制提交哈希")}
          aria-label={t("复制提交哈希")}
          onClick={() => void copyHash(item.hash)}
        >
          <code>{item.short}</code>
          {copied === item.hash ? (
            <Check size={12} aria-hidden="true" />
          ) : (
            <Copy size={12} aria-hidden="true" />
          )}
        </UnstyledButton>
      ),
    },
    {
      title: t("说明"),
      dataIndex: "subject",
      key: "subject",
      ellipsis: true,
      render: (value: string) => (
        <Tooltip title={value}>
          <span>{value}</span>
        </Tooltip>
      ),
    },
    {title: t("作者"), dataIndex: "author", key: "author", width: 132, ellipsis: true},
    {
      title: t("时间"),
      dataIndex: "date",
      key: "date",
      width: 148,
      render: (value: string) => (
        <Tooltip title={time(value, language)}>
          <span className="git-time">{timeAgo(value, language)}</span>
        </Tooltip>
      ),
    },
  ];

  function renderGroup(label: string, items: ChangeEntry[], allAction: "stage" | "unstage" | null) {
    if (!items.length) return null;
    return (
      <div className="git-change-group">
        <div className="git-group-head">
          <span>{label}</span>
          <span className="git-count">{items.length}</span>
          {allAction && canWrite && (
            <UnstyledButton
              type="button"
              className="git-link"
              disabled={busy}
              onClick={() =>
                void (allAction === "stage"
                  ? stage(items.map((item) => item.path))
                  : unstage(items.map((item) => item.path)))
              }
            >
              {allAction === "stage" ? t("全部暂存") : t("全部移出暂存")}
            </UnstyledButton>
          )}
        </div>
        {items.map((entry) => (
          <div key={entry.key} className="git-change" data-active={entry.key === selected}>
            <UnstyledButton
              type="button"
              className="git-change-main"
              title={entry.path}
              onClick={() => setSelected(entry.key)}
            >
              <span className={`git-status is-${entry.status}`}>{STATUS_LETTER[entry.status] ?? "?"}</span>
              <span className="git-change-name">{nameOf(entry.path)}</span>
              <span className="git-change-stats">
                {entry.added ? <span className="git-add">+{entry.added}</span> : null}
                {entry.removed ? <span className="git-del">−{entry.removed}</span> : null}
              </span>
              {dirOf(entry.path) && <span className="git-change-dir">{dirOf(entry.path)}</span>}
            </UnstyledButton>
            {canWrite && (
              <UnstyledButton
                type="button"
                className="git-change-action"
                disabled={busy}
                aria-label={entry.staged ? t("移出暂存") : t("暂存")}
                title={entry.staged ? t("移出暂存") : t("暂存")}
                onClick={() => void (entry.staged ? unstage([entry.path]) : stage([entry.path]))}
              >
                {entry.staged ? (
                  <Undo2 size={13} aria-hidden="true" />
                ) : (
                  <Upload size={13} aria-hidden="true" />
                )}
              </UnstyledButton>
            )}
          </div>
        ))}
      </div>
    );
  }

  if (closed) {
    return (
      <div className="workspace-page git-page git-page-empty">
        <div className="git-blank">
          <Empty
            image={Empty.PRESENTED_IMAGE_SIMPLE}
            description={
              <div className="git-blank-text">
                <span>{t("平台还没有开放 git 能力：需要先划定允许操作的仓库目录。")}</span>
                {me?.platform_admin ? (
                  <Button type="primary" onClick={() => navigate("/repodirs")}>
                    {t("去配置仓库目录")}
                  </Button>
                ) : (
                  <small className="muted">{t("请联系平台管理员配置。")}</small>
                )}
              </div>
            }
          />
        </div>
      </div>
    );
  }

  if (loading) {
    return (
      <div className="workspace-page git-page git-page-empty">
        <div className="git-blank">
          <Spin />
        </div>
      </div>
    );
  }

  if (!repos.length) {
    return (
      <div className="workspace-page git-page git-page-empty">
        <div className="git-blank">
          <Empty
            image={Empty.PRESENTED_IMAGE_SIMPLE}
            description={
              <div className="git-blank-text">
                <span>{t("还没有任何仓库目录，代码仓库页会显示为未开放。")}</span>
                {me?.platform_admin && (
                  <Button type="primary" onClick={() => navigate("/repodirs")}>
                    {t("去配置仓库目录")}
                  </Button>
                )}
              </div>
            }
          />
        </div>
      </div>
    );
  }

  const broken = status
    ? !status.is_repo
      ? t("这个目录不是 git 仓库。")
      : !status.git_available
        ? t("服务器上没有安装 git。")
        : null
    : null;
  const canCommit = Boolean(canWrite && message.trim() && staged.length > 0);

  return (
    <div className="workspace-page git-page">
      <div className="git-bar">
        <Select
          className="git-repo"
          size="small"
          value={repo || undefined}
          onChange={(value) => {
            setRepo(String(value));
            setMessage("");
            setSelected("");
            setHistoryLimit(HISTORY_STEP);
            setTab("changes");
          }}
          aria-label={t("选择仓库")}
          options={repos.map((item) => ({value: item.id, label: item.name}))}
        />
        {status && (
          <div className="git-bar-info">
            <span className="git-branch">
              <GitBranch size={13} aria-hidden="true" />
              {status.branch ?? t("游离 HEAD")}
            </span>
            {status.upstream && <span className="git-upstream">{status.upstream}</span>}
            {(status.ahead > 0 || status.behind > 0) && (
              <Tooltip title={t("领先 {0} / 落后 {1}", status.ahead, status.behind)}>
                <span className="git-track">
                  {status.ahead > 0 && <span className="git-ahead">↑{status.ahead}</span>}
                  {status.behind > 0 && <span className="git-behind">↓{status.behind}</span>}
                </span>
              </Tooltip>
            )}
            <span className="git-sep" aria-hidden="true">
              ·
            </span>
            <span className="git-bar-summary">
              {t("{0} 个文件改动，+{1} / −{2}", status.file_count, status.added, status.removed)}
            </span>
          </div>
        )}
        <span className="git-bar-spacer" />
        <Tooltip title={t("刷新")}>
          <Button
            size="small"
            icon={<RefreshCw size={14} aria-hidden="true" />}
            aria-label={t("刷新")}
            loading={refreshing}
            disabled={!repo}
            onClick={() => void refresh()}
          />
        </Tooltip>
      </div>

      {broken ? (
        <div className="git-pane git-blank">
          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={broken} />
        </div>
      ) : (
        <div className="git-workbench">
          <section className="git-pane git-changes" aria-label={t("改动")}>
            <div className="git-pane-head">
              <b>{t("改动")}</b>
              <span className="git-count">{entries.length}</span>
            </div>
            <div className="git-change-list">
              {renderGroup(t("未暂存"), unstaged, "stage")}
              {renderGroup(t("已暂存"), staged, "unstage")}
              {!entries.length && (
                <div className="git-blank">
                  <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t("工作区是干净的。")} />
                </div>
              )}
            </div>
            <div className="git-commit">
              <Input.TextArea
                className="git-commit-input"
                rows={3}
                value={message}
                onChange={(event) => setMessage(event.target.value)}
                onKeyDown={(event) => {
                  if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
                    event.preventDefault();
                    void commit();
                  }
                }}
                placeholder={t("提交信息：说清楚改了什么、为什么")}
              />
              <div className="git-commit-meta">
                <span>{staged.length ? t("已暂存 {0} 个文件", staged.length) : t("还没有暂存的文件")}</span>
                <span className="git-commit-hint">{t("Ctrl + Enter 提交")}</span>
              </div>
              <Button type="primary" block loading={busy} disabled={!canCommit} onClick={() => void commit()}>
                {t("提交")}
              </Button>
              {!canWrite && <small className="muted">{t("需要 invoke:tools 权限")}</small>}
            </div>
          </section>

          <section className="git-pane git-detail">
            <div className="ui-tabs ui-tabs-small">
              <div className="ui-tabs-nav" role="tablist" aria-label={t("改动")}>
                <div className="ui-tabs-list">
                  <UnstyledButton
                    type="button"
                    role="tab"
                    id="git-tab-changes"
                    aria-selected={tab === "changes"}
                    aria-controls="git-panel-changes"
                    data-active={tab === "changes" ? "" : undefined}
                    className={`ui-tabs-tab${tab === "changes" ? " is-active" : ""}`}
                    onClick={() => setTab("changes")}
                  >
                    <span>
                      {t("变更")}
                      {entries.length ? ` ${entries.length}` : ""}
                    </span>
                  </UnstyledButton>
                  <UnstyledButton
                    type="button"
                    role="tab"
                    id="git-tab-history"
                    aria-selected={tab === "history"}
                    aria-controls="git-panel-history"
                    data-active={tab === "history" ? "" : undefined}
                    className={`ui-tabs-tab${tab === "history" ? " is-active" : ""}`}
                    onClick={() => setTab("history")}
                  >
                    <span>{t("提交记录")}</span>
                  </UnstyledButton>
                </div>
              </div>
            </div>

            {tab === "changes" ? (
              <div
                className="git-diff"
                id="git-panel-changes"
                role="tabpanel"
                aria-labelledby="git-tab-changes"
              >
                {selectedEntry && (
                  <div className="git-diff-head">
                    <span className={`git-status is-${selectedEntry.status}`}>
                      {STATUS_LETTER[selectedEntry.status] ?? "?"}
                    </span>
                    <Tooltip title={selectedEntry.path}>
                      <code>{selectedEntry.path}</code>
                    </Tooltip>
                    <span className="git-bar-spacer" />
                    {canWrite && (
                      <Button
                        size="small"
                        disabled={busy}
                        onClick={() =>
                          void (selectedEntry.staged
                            ? unstage([selectedEntry.path])
                            : stage([selectedEntry.path]))
                        }
                      >
                        {selectedEntry.staged ? t("移出暂存") : t("暂存")}
                      </Button>
                    )}
                  </div>
                )}
                <DiffView
                  body={currentDiff?.body ?? ""}
                  loading={Boolean(selectedEntry) && !currentDiff}
                  error={currentDiff?.error ?? null}
                  emptyText={selectedEntry ? t("没有差异内容。") : t("选择左侧文件查看差异")}
                />
                {currentDiff?.truncated && (
                  <div className="git-diff-foot">{t("差异太大，只显示了前面一部分。")}</div>
                )}
              </div>
            ) : (
              <div
                className="git-history"
                id="git-panel-history"
                role="tabpanel"
                aria-labelledby="git-tab-history"
              >
                <Table<GitCommit>
                  rowKey="hash"
                  size="small"
                  columns={commitColumns}
                  dataSource={commits}
                  pagination={false}
                  locale={{
                    emptyText: (
                      <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t("还没有提交记录。")} />
                    ),
                  }}
                />
                {commits.length >= historyLimit && historyLimit < HISTORY_MAX && (
                  <div className="git-history-more">
                    <Button
                      size="small"
                      onClick={() => setHistoryLimit((value) => Math.min(HISTORY_MAX, value + HISTORY_STEP))}
                    >
                      {t("加载更多")}
                    </Button>
                  </div>
                )}
              </div>
            )}
          </section>
        </div>
      )}
    </div>
  );
}
