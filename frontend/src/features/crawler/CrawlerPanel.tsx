import {lazy, Suspense, useCallback, useEffect, useMemo, useState} from "react";
import {
  Alert,
  Button,
  Card,
  Checkbox,
  Drawer,
  Empty,
  Input,
  Select,
  Inline,
  Table,
  Tag,
  Tooltip,
} from "@prism/ui";
import type {TableColumnsType} from "@prism/ui";
import {Download, Eye, Play, Plus, RefreshCw, Square} from "lucide-react";
import {Modal} from "@prism/ui";
import {api, downloadCrawlFile} from "../../api";
import type {CrawlFile, CrawlJob, CrawlJobDetail, CrawlJobStatus, CrawlPage} from "../../types";
import {time} from "../../shared/format";
import {usePreferences} from "../../preferences/Preferences";
import {useAuth} from "../../stores/auth";
import {workspaceLanguage} from "../chat/composer/workspaceFileKind";
import "./crawler.css";

const WorkspaceFileEditor = lazy(() => import("../chat/composer/WorkspaceFileEditor"));

const ACTIVE: readonly string[] = ["queued", "running"];

const STATUS_LABEL: Record<CrawlJobStatus, string> = {
  queued: "排队中",
  running: "抓取中",
  succeeded: "已完成",
  failed: "失败",
  cancelled: "已取消",
};

const STATUS_COLOR: Record<CrawlJobStatus, "default" | "processing" | "success" | "error" | "warning"> = {
  queued: "default",
  running: "processing",
  succeeded: "success",
  failed: "error",
  cancelled: "warning",
};

function isKnownStatus(status: string): status is CrawlJobStatus {
  return Object.hasOwn(STATUS_LABEL, status);
}

function isActive(job: CrawlJob | CrawlJobDetail | null): boolean {
  return !!job && ACTIVE.includes(job.status);
}

function formatBytes(size: number): string {
  if (size < 1024) return `${size} B`;
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KiB`;
  return `${(size / 1024 / 1024).toFixed(1)} MiB`;
}

function seedLabel(job: CrawlJob): string {
  const first = job.seed_urls[0] ?? "";
  try {
    const host = new URL(first).hostname;
    return job.seed_urls.length > 1 ? `${host} +${job.seed_urls.length - 1}` : host;
  } catch {
    return first;
  }
}

/** 兼容旧后端：详情没有 pages 时，直接读 manifest.jsonl 还原页面记录。 */
function parseManifest(text: string): CrawlPage[] {
  const records = new Map<string, CrawlPage>();
  const order: string[] = [];
  for (const line of text.split(/\r?\n/)) {
    if (!line.trim()) continue;
    try {
      const raw = JSON.parse(line) as Record<string, unknown>;
      const url = String(raw.canonical_url ?? raw.url ?? "");
      if (!url) continue;
      if (!records.has(url)) order.push(url);
      records.set(url, {
        url,
        final_url: String(raw.final_url ?? ""),
        status: String(raw.status ?? ""),
        title: String(raw.title ?? ""),
        http_status: Number(raw.http_status) || 0,
        error: String(raw.error ?? ""),
        depth: Number(raw.depth) || 0,
        html_path: String(raw.html_path ?? ""),
        text_path: String(raw.text_path ?? ""),
      });
    } catch {
      // manifest 可能因为任务被强杀而有半行 JSON，忽略坏行。
    }
  }
  return order.slice(0, 2000).map((url) => records.get(url) as CrawlPage);
}

export function CrawlerPanel({onError}: {onError: (err: unknown) => void}) {
  const {t, language} = usePreferences();
  const me = useAuth((state) => state.me);
  const canWrite = me?.permissions.includes("write:agents") ?? false;
  const locale = language === "en" ? "en-US" : "zh-CN";

  const [jobs, setJobs] = useState<CrawlJob[]>([]);
  const [selectedId, setSelectedId] = useState("");
  const [detail, setDetail] = useState<CrawlJobDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [unavailable, setUnavailable] = useState(false);
  const [createOpen, setCreateOpen] = useState(false);
  const [preview, setPreview] = useState<{path: string; content: string; loading: boolean} | null>(null);

  const [urls, setUrls] = useState("");
  const [maxDepth, setMaxDepth] = useState("2");
  const [maxPages, setMaxPages] = useState("50");
  const [delay, setDelay] = useState("1");
  const [sameOrigin, setSameOrigin] = useState(true);
  const [respectRobots, setRespectRobots] = useState(true);

  const loadJobs = useCallback(async () => {
    try {
      const page = await api.crawlJobs();
      setJobs(page.items);
      setUnavailable(false);
      // 不自动选中第一条：详情由「查看」显式打开，避免点击后看不出反馈。
      setSelectedId((current) => (page.items.some((item) => item.id === current) ? current : ""));
    } catch (err) {
      if ((err as {status?: number}).status === 404) setUnavailable(true);
      else onError(err);
    } finally {
      setLoading(false);
    }
  }, [onError]);

  const loadDetail = useCallback(
    async (id: string) => {
      if (!id) {
        setDetail(null);
        return;
      }
      try {
        const next = await api.crawlJob(id);
        if (!next.pages?.length && next.files.some((file) => file.path === "manifest.jsonl")) {
          try {
            next.pages = parseManifest(await api.crawlFileText(id, "manifest.jsonl"));
          } catch {
            next.pages = [];
          }
        }
        setDetail(next);
      } catch (err) {
        if ((err as {status?: number}).status !== 404) onError(err);
      }
    },
    [onError],
  );

  useEffect(() => {
    void loadJobs();
  }, [loadJobs]);

  useEffect(() => {
    void loadDetail(selectedId);
  }, [loadDetail, selectedId]);

  function viewJob(id: string) {
    setSelectedId(id);
  }

  async function openPreview(file: CrawlFile) {
    if (!selectedId) return;
    const jobId = selectedId;
    setPreview({path: file.path, content: "", loading: true});
    try {
      const content = await api.crawlFileText(jobId, file.path);
      setPreview((current) =>
        current && current.path === file.path ? {...current, content, loading: false} : current,
      );
    } catch (err) {
      setPreview(null);
      onError(err);
    }
  }

  const polling = useMemo(
    () => jobs.some((job) => ACTIVE.includes(job.status)) || isActive(detail),
    [detail, jobs],
  );

  useEffect(() => {
    if (!polling) return;
    const timer = window.setInterval(() => {
      void loadJobs();
      if (selectedId) void loadDetail(selectedId);
    }, 2000);
    return () => window.clearInterval(timer);
  }, [loadDetail, loadJobs, polling, selectedId]);

  async function createJob() {
    if (!canWrite || unavailable || busy) return;
    const seeds = urls
      .split(/\r?\n/)
      .map((line) => line.trim())
      .filter(Boolean);
    if (!seeds.length) return;
    setBusy(true);
    try {
      await api.createCrawlJob({
        urls: seeds,
        max_depth: Number(maxDepth) || 0,
        max_pages: Number(maxPages) || 1,
        delay_seconds: Number(delay) || 0,
        same_origin: sameOrigin,
        respect_robots: respectRobots,
      });
      setUrls("");
      setCreateOpen(false);
      await loadJobs();
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  async function cancelJob(job: CrawlJob) {
    setBusy(true);
    try {
      await api.cancelCrawlJob(job.id);
      await loadJobs();
      if (job.id === selectedId) await loadDetail(job.id);
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  const jobColumns: TableColumnsType<CrawlJob> = [
    {
      title: t("状态"),
      dataIndex: "status",
      key: "status",
      width: 96,
      render: (_value, {status}) =>
        isKnownStatus(status) ? (
          <Tag color={STATUS_COLOR[status]}>{t(STATUS_LABEL[status])}</Tag>
        ) : (
          <Tag>{status}</Tag>
        ),
    },
    {
      title: t("种子站点"),
      dataIndex: "seed_urls",
      key: "seed",
      ellipsis: true,
      render: (_value, job) => (
        <Tooltip title={job.seed_urls.join("\n")}>
          <span>{seedLabel(job)}</span>
        </Tooltip>
      ),
    },
    {
      title: t("已保存"),
      dataIndex: "saved_count",
      key: "saved_count",
      width: 80,
    },
    {
      title: t("失败"),
      dataIndex: "failed_count",
      key: "failed_count",
      width: 70,
    },
    {
      title: t("跳过"),
      dataIndex: "skipped_count",
      key: "skipped_count",
      width: 70,
    },
    {
      title: t("创建时间"),
      dataIndex: "created_at",
      key: "created_at",
      width: 160,
      render: (value: string) => time(value, locale),
    },
    {
      title: t("操作"),
      key: "actions",
      width: 140,
      render: (_value, job) => (
        <Inline size={4}>
          <Button size="small" type="text" onClick={() => viewJob(job.id)}>
            {t("查看")}
          </Button>
          {canWrite && ACTIVE.includes(job.status) && (
            <Button size="small" danger type="text" disabled={busy} onClick={() => void cancelJob(job)}>
              {t("取消")}
            </Button>
          )}
        </Inline>
      ),
    },
  ];

  const pageColumns: TableColumnsType<CrawlPage> = [
    {
      title: t("状态"),
      dataIndex: "status",
      key: "status",
      width: 90,
      render: (value: string) => {
        if (value === "saved") return <Tag color="success">{t("已保存")}</Tag>;
        if (value === "failed") return <Tag color="error">{t("失败")}</Tag>;
        if (value === "skipped") return <Tag color="warning">{t("跳过")}</Tag>;
        return <Tag>{value}</Tag>;
      },
    },
    {
      title: t("页面"),
      dataIndex: "url",
      key: "url",
      ellipsis: true,
      render: (_value, page) => (
        <Tooltip title={page.url}>
          <div className="crawler-page-cell">
            <span className="crawler-page-title">{page.title || page.url}</span>
            {page.title && <small>{page.url}</small>}
          </div>
        </Tooltip>
      ),
    },
    {title: t("深度"), dataIndex: "depth", key: "depth", width: 64},
    {
      title: t("结果"),
      key: "note",
      ellipsis: true,
      render: (_value, page) => {
        if (page.error) {
          const reason: Record<string, string> = {
            robots_disallowed: t("robots.txt 禁止抓取"),
            unsupported_content_type: t("不支持的内容类型"),
          };
          return <span className="crawler-page-note">{reason[page.error] ?? page.error}</span>;
        }
        if (page.status === "saved") {
          return <span className="crawler-page-note">{page.text_path || page.html_path || t("已保存")}</span>;
        }
        if (page.http_status) return <span className="crawler-page-note">HTTP {page.http_status}</span>;
        return null;
      },
    },
  ];

  const fileColumns: TableColumnsType<CrawlFile> = [
    {
      title: t("文件"),
      dataIndex: "path",
      key: "path",
      ellipsis: true,
      render: (value: string) => (
        <Tooltip title={value}>
          <span className="crawler-file-path">{value}</span>
        </Tooltip>
      ),
    },
    {
      title: t("大小"),
      dataIndex: "size",
      key: "size",
      width: 90,
      render: (value: number) => formatBytes(value),
    },
    {
      title: t("操作"),
      key: "download",
      width: 170,
      render: (_value, file) => (
        <Inline size={4}>
          <Button size="small" type="text" icon={<Eye size={14} />} onClick={() => void openPreview(file)}>
            {t("预览")}
          </Button>
          <Button
            size="small"
            type="text"
            icon={<Download size={14} />}
            onClick={() => {
              const name = file.path.split("/").pop() || file.path;
              void downloadCrawlFile(selectedId, file.path, name).catch(onError);
            }}
          >
            {t("下载")}
          </Button>
        </Inline>
      ),
    },
  ];

  return (
    <div className="workspace-page crawler-page">
      <header className="crawler-header">
        <div>
          <p className="muted">
            {t("把公开网页抓成本地目录：原始 HTML、正文 .txt 和 manifest.jsonl。不执行 JS、不登录。")}
          </p>
        </div>
        <Inline wrap size={8}>
          <Button icon={<RefreshCw size={14} />} loading={loading} onClick={() => void loadJobs()}>
            {t("刷新")}
          </Button>
          <Button
            variant="primary"
            icon={<Plus size={16} />}
            disabled={!canWrite || busy}
            onClick={() => setCreateOpen(true)}
          >
            {t("新建抓取任务")}
          </Button>
        </Inline>
      </header>

      {unavailable && (
        <Alert
          type="warning"
          showIcon
          message={t("网页爬虫未启用")}
          description={t("请在服务端设置 CRAWLER_ENABLED=true 后重启。")}
        />
      )}

      <Modal
        footer={null}
        open={createOpen}
        onOpenChange={(open) => {
          if (!busy) setCreateOpen(open);
        }}
        title={t("新建抓取任务")}
        closeLabel={t("关闭")}
        closeDisabled={busy}
        wide
      >
        {unavailable && (
          <Alert type="warning" showIcon message={t("请在服务端设置 CRAWLER_ENABLED=true 后重启。")} />
        )}
        <div className="crawler-form">
          <label className="crawler-field crawler-field-wide">
            <span>{t("种子 URL（一行一个）")}</span>
            <Input.TextArea
              rows={3}
              value={urls}
              onChange={(event) => setUrls(event.target.value)}
              placeholder={"https://example.com/docs\nhttps://example.com/blog"}
              disabled={!canWrite || busy}
            />
          </label>
          <div className="crawler-options">
            <label className="crawler-field">
              <span>{t("深度")}</span>
              <Select
                value={maxDepth}
                onChange={setMaxDepth}
                options={[
                  {value: "0", label: t("只抓种子")},
                  {value: "1", label: "1"},
                  {value: "2", label: "2"},
                  {value: "3", label: "3"},
                ]}
                disabled={!canWrite || busy}
              />
            </label>
            <label className="crawler-field">
              <span>{t("最多页数")}</span>
              <Input
                type="number"
                min={1}
                max={200}
                value={maxPages}
                onChange={(event) => setMaxPages(event.target.value)}
                disabled={!canWrite || busy}
              />
            </label>
            <label className="crawler-field">
              <span>{t("每页间隔（秒）")}</span>
              <Input
                type="number"
                min={0}
                max={10}
                step={0.5}
                value={delay}
                onChange={(event) => setDelay(event.target.value)}
                disabled={!canWrite || busy}
              />
            </label>
          </div>
          <div className="crawler-checkboxes">
            <Inline wrap size={16}>
              <Checkbox
                checked={sameOrigin}
                onChange={(event) => setSameOrigin(event.target.checked)}
                disabled={!canWrite || busy}
              >
                {t("只抓同站链接")}
              </Checkbox>
              <Checkbox
                checked={respectRobots}
                onChange={(event) => setRespectRobots(event.target.checked)}
                disabled={!canWrite || busy}
              >
                {t("遵守 robots.txt")}
              </Checkbox>
              <Tooltip title={t("任务产物只写入服务端受控目录，不会写到任意路径。")}>
                <span className="muted">{t("产物目录由服务端管理")}</span>
              </Tooltip>
            </Inline>
          </div>
          <div className="crawler-submit">
            <Button disabled={busy} onClick={() => setCreateOpen(false)}>
              {t("取消")}
            </Button>
            <Button
              variant="primary"
              icon={<Play size={15} />}
              loading={busy}
              disabled={!canWrite || unavailable || busy || !urls.trim()}
              onClick={() => void createJob()}
            >
              {t("开始抓取")}
            </Button>
            {!canWrite && <span className="muted">{t("当前角色没有写权限，只能查看任务。")}</span>}
          </div>
        </div>
      </Modal>

      <Card title={t("任务记录")} extra={<span className="muted">{t("共 {0} 个", jobs.length)}</span>}>
        <Table
          columns={jobColumns}
          dataSource={jobs}
          rowKey="id"
          loading={loading}
          scroll={{x: 680}}
          locale={{emptyText: <Empty description={t("还没有抓取任务")} />}}
          onRow={(job) => ({onClick: () => viewJob(job.id)})}
          rowClassName={(job) => (job.id === selectedId ? "crawler-row-active" : "")}
        />
      </Card>

      <Drawer
        placement="right"
        width="min(820px, 100vw)"
        className="crawler-detail-drawer"
        open={Boolean(selectedId)}
        title={t("任务详情")}
        extra={
          detail ? (
            <Inline size={8}>
              {isKnownStatus(detail.status) ? (
                <Tag color={STATUS_COLOR[detail.status]}>{t(STATUS_LABEL[detail.status])}</Tag>
              ) : (
                <Tag>{detail.status}</Tag>
              )}
              {canWrite && ACTIVE.includes(detail.status) && (
                <Button
                  size="small"
                  danger
                  icon={<Square size={14} />}
                  loading={busy}
                  onClick={() => void cancelJob(detail)}
                >
                  {t("取消任务")}
                </Button>
              )}
            </Inline>
          ) : null
        }
        onClose={() => {
          setSelectedId("");
          setDetail(null);
          setPreview(null);
        }}
      >
        {detail ? (
          <div className="crawler-detail-content">
            <div className="crawler-stats">
              <div>
                <strong>{detail.saved_count}</strong>
                <span>{t("已保存")}</span>
              </div>
              <div>
                <strong>{detail.failed_count}</strong>
                <span>{t("失败")}</span>
              </div>
              <div>
                <strong>{detail.skipped_count}</strong>
                <span>{t("跳过")}</span>
              </div>
              <div>
                <strong>{detail.max_depth}</strong>
                <span>{t("深度")}</span>
              </div>
              <div>
                <strong>{detail.max_pages}</strong>
                <span>{t("页数上限")}</span>
              </div>
            </div>
            {detail.error && <Alert type="error" showIcon message={detail.error} />}
            <div className="crawler-pages">
              <h3>{t("页面记录")}</h3>
              <Table
                columns={pageColumns}
                dataSource={detail.pages ?? []}
                rowKey="url"
                pagination={{pageSize: 8, pageSizeOptions: [8, 20, 50], client: true}}
                scroll={{x: 560}}
                locale={{
                  emptyText: (
                    <Empty
                      description={t(
                        detail.status === "succeeded"
                          ? "本次没有页面进入记录，可能被 robots.txt 跳过。"
                          : "任务完成后这里会显示每一页的抓取结果。",
                      )}
                    />
                  ),
                }}
              />
            </div>
            <div className="crawler-detail-grid">
              <div>
                <h3>{t("抓取日志")}</h3>
                <pre className="crawler-log">{detail.log_tail || t("暂无日志")}</pre>
              </div>
              <div>
                <h3>{t("本地文件")}</h3>
                <Table
                  columns={fileColumns}
                  dataSource={detail.files}
                  rowKey="path"
                  locale={{emptyText: <Empty description={t("运行后这里会出现 HTML / 文本 / manifest")} />}}
                />
              </div>
            </div>
            <p className="crawler-output">
              {t("输出目录：")}
              <code>{detail.output_dir}</code>
            </p>
          </div>
        ) : (
          <div className="crawler-drawer-loading">{t("加载中…")}</div>
        )}
      </Drawer>

      <Modal
        footer={null}
        open={preview !== null}
        onOpenChange={(open) => {
          if (!open) setPreview(null);
        }}
        title={preview ? `${t("预览")} · ${preview.path}` : t("预览")}
        closeLabel={t("关闭")}
        width={960}
      >
        {preview && (
          <div className="crawler-file-preview">
            {preview.loading ? (
              <div className="crawler-drawer-loading">{t("加载中…")}</div>
            ) : (
              <Suspense fallback={<div className="crawler-drawer-loading">{t("加载中…")}</div>}>
                <WorkspaceFileEditor
                  value={preview.content}
                  language={workspaceLanguage(preview.path)}
                  wordWrap
                />
              </Suspense>
            )}
          </div>
        )}
      </Modal>
    </div>
  );
}
