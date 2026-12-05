import {useCallback, useEffect, useMemo, useState} from "react";
import {useNavigate} from "react-router-dom";
import {Button, Card, Empty, Input, Modal, Select, Space, Table, Tag, Tooltip} from "../../shared/ui/kit";
import type {TableColumnsType} from "../../shared/ui/kit";
import {Diff, Undo2, Upload as UploadIcon} from "lucide-react";
import {api} from "../../api";
import type {GitCommit, GitRepository, GitStatus} from "../../types";
import {time} from "../../shared/format";
import {usePreferences} from "../../preferences/Preferences";
import {useAuth} from "../../stores/auth";

/** 状态里同一个文件可能出现两次（已暂存一份、未暂存一份），这里合并成一行。 */
interface FileRow {
  path: string;
  status: string;
  staged: boolean;
  unstaged: boolean;
  added: number;
  removed: number;
}

const STATUS_COLOR: Record<string, string> = {
  modified: "gold",
  added: "green",
  deleted: "red",
  renamed: "blue",
  copied: "blue",
  typechange: "purple",
  untracked: "default",
  conflicted: "red",
};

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
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [diff, setDiff] = useState<{path: string; body: string} | null>(null);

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

  const reload = useCallback(async () => {
    if (!repo) return;
    try {
      const [next, log] = await Promise.all([api.gitStatus(repo), api.gitLog(repo, 20)]);
      setStatus(next);
      setCommits(log.commits);
    } catch (err) {
      onError(err);
    }
  }, [repo, onError]);

  useEffect(() => {
    void reload();
  }, [reload]);

  const rows = useMemo<FileRow[]>(() => {
    const map = new Map<string, FileRow>();
    for (const file of status?.files ?? []) {
      const row = map.get(file.path) ?? {
        path: file.path,
        status: file.status,
        staged: false,
        unstaged: false,
        added: 0,
        removed: 0,
      };
      if (file.staged) row.staged = true;
      else row.unstaged = true;
      row.added += file.added ?? 0;
      row.removed += file.removed ?? 0;
      map.set(file.path, row);
    }
    return [...map.values()];
  }, [status]);

  async function stage(paths: string[]) {
    if (!repo || !paths.length) return;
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
    if (!repo || !paths.length) return;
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
    if (!repo || !message.trim()) return;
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

  async function showDiff(row: FileRow) {
    if (!repo) return;
    try {
      const body = await api.gitDiff(repo, row.path, row.staged && !row.unstaged);
      setDiff({path: row.path, body: body.diff});
    } catch (err) {
      onError(err);
    }
  }

  const columns: TableColumnsType<FileRow> = [
    {
      title: t("文件"),
      dataIndex: "path",
      key: "path",
      ellipsis: true,
      render: (value: string, row) => (
        <Space size={4}>
          <code>{value}</code>
          {row.staged && <Tag color="blue">{t("已暂存")}</Tag>}
          {row.unstaged && <Tag>{t("未暂存")}</Tag>}
        </Space>
      ),
    },
    {
      title: t("状态"),
      dataIndex: "status",
      key: "status",
      width: 110,
      render: (value: string) => <Tag color={STATUS_COLOR[value] ?? value}>{value}</Tag>,
    },
    {title: "+", dataIndex: "added", key: "added", width: 64, align: "right"},
    {title: "−", dataIndex: "removed", key: "removed", width: 64, align: "right"},
    {
      title: "",
      key: "actions",
      width: 132,
      align: "right",
      render: (_, row) => (
        <Space size={0}>
          <Tooltip title={t("查看差异")}>
            <Button
              size="small"
              type="text"
              icon={<Diff size={16} />}
              aria-label={t("查看差异")}
              disabled={busy}
              onClick={() => void showDiff(row)}
            />
          </Tooltip>
          {canWrite && !row.staged && (
            <Tooltip title={t("暂存")}>
              <Button
                size="small"
                type="text"
                icon={<UploadIcon size={16} />}
                aria-label={t("暂存")}
                disabled={busy}
                onClick={() => void stage([row.path])}
              />
            </Tooltip>
          )}
          {canWrite && row.staged && (
            <Tooltip title={t("移出暂存")}>
              <Button
                size="small"
                type="text"
                icon={<Undo2 size={16} />}
                aria-label={t("移出暂存")}
                disabled={busy}
                onClick={() => void unstage([row.path])}
              />
            </Tooltip>
          )}
        </Space>
      ),
    },
  ];

  if (closed) {
    return (
      <div className="workspace-page git-page git-page-empty">
        <Card size="small">
          <Empty
            image={Empty.PRESENTED_IMAGE_SIMPLE}
            description={
              <Space direction="vertical" size={10}>
                <span>{t("平台还没有开放 git 能力：需要先划定允许操作的仓库目录。")}</span>
                {me?.platform_admin ? (
                  <Button type="primary" onClick={() => navigate("/repodirs")}>
                    {t("去配置仓库目录")}
                  </Button>
                ) : (
                  <small className="muted">{t("请联系平台管理员配置。")}</small>
                )}
              </Space>
            }
          />
        </Card>
      </div>
    );
  }

  return (
    <div className="workspace-page git-page">
      <div className="workspace-page-split">
        <Card size="small" title={t("仓库")}>
          <div className="stack">
            <Select
              value={repo || undefined}
              onChange={setRepo}
              style={{width: "100%"}}
              aria-label={t("选择仓库")}
              loading={loading}
              options={repos.map((item) => ({value: item.id, label: item.name}))}
            />
            {status && (
              <div className="row">
                <b>{status.branch ?? t("游离 HEAD")}</b>
                <small className="muted">
                  {status.upstream ? `${status.upstream} · ` : " "}
                  {t("领先 {0} / 落后 {1}", status.ahead, status.behind)}
                </small>
                <small className="muted">
                  {t("{0} 个文件改动，+{1} / −{2}", status.file_count, status.added, status.removed)}
                </small>
              </div>
            )}
            <Button onClick={() => void reload()} disabled={!repo}>
              {t("刷新")}
            </Button>
          </div>
        </Card>

        <Card
          size="small"
          title={t("提交暂存区")}
          extra={canWrite ? undefined : <span className="muted">{t("需要 invoke:tools 权限")}</span>}
        >
          <div className="stack">
            <Input.TextArea
              rows={3}
              value={message}
              onChange={(event) => setMessage(event.target.value)}
              placeholder={t("提交信息：说清楚改了什么、为什么")}
            />
            <Button
              type="primary"
              disabled={busy || !canWrite || !message.trim() || !repo}
              onClick={() => void commit()}
            >
              {t("提交")}
            </Button>
          </div>
        </Card>
      </div>

      <Card
        size="small"
        title={t("改动")}
        extra={<span className="muted">{t("暂存只是放进索引，提交才会写进历史")}</span>}
      >
        <Table<FileRow>
          rowKey="path"
          size="small"
          columns={columns}
          dataSource={rows}
          pagination={false}
          scroll={{x: 640}}
          locale={{
            emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t("工作区是干净的。")} />,
          }}
        />
      </Card>

      <Card size="small" title={t("提交记录")}>
        <ul className="feed">
          {commits.map((item) => (
            <li key={item.hash}>
              <code>{item.short}</code> {item.subject}
              <small className="muted">
                {" "}
                · {item.author} · {time(item.date, language)}
              </small>
            </li>
          ))}
        </ul>
        {!commits.length && <small className="muted">{t("还没有提交记录。")}</small>}
      </Card>

      <Modal
        open={Boolean(diff)}
        onCancel={() => setDiff(null)}
        footer={null}
        width={760}
        title={diff ? t("差异：{0}", diff.path) : ""}
      >
        <pre className="mono" style={{maxHeight: "60vh", overflow: "auto", whiteSpace: "pre-wrap"}}>
          {diff?.body || t("没有差异内容。")}
        </pre>
      </Modal>
    </div>
  );
}
