import {lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState} from "react";
import {usePolling} from "../../shared/usePolling";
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
  Tabs,
  Tag,
  Tooltip,
  UnstyledButton,
} from "@prism/ui";
import type {TableColumnsType} from "@prism/ui";
import {BookPlus, Code2, Download, Eye, Play, Plus, RefreshCw, Square} from "lucide-react";
import {Modal} from "@prism/ui";
import {api, downloadCrawlFile} from "../../api";
import type {
  CrawlFile,
  CrawlJob,
  CrawlJobDetail,
  CrawlJobStatus,
  CrawlPage,
  KnowledgeBase,
  KnowledgeDocument,
} from "../../types";
import {time} from "../../shared/format";
import {usePreferences} from "../../preferences/Preferences";
import {useAuth} from "../../stores/auth";
import {useUi} from "../../stores/ui";
import {formatPreviewContent, isHtmlFile, workspaceLanguage} from "../chat/composer/workspaceFileKind";
import {buildHtmlPreview} from "../chat/composer/htmlPreview";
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

/** 爬虫文件在知识库里的位置：`pages/<host>/x` -> `crawler/<host>`，与任务 ID 无关。 */
function knowledgeDestination(file: CrawlFile): {name: string; folderPath: string} {
  const segments = file.path.replace(/^pages\//, "").split("/");
  const name = segments.pop() ?? file.path;
  return {name, folderPath: ["crawler", ...segments].join("/")};
}

/** 找出该知识库里之前从爬虫导入的文档，重新爬取后按文件名覆盖而不是重复新增。 */
async function loadCrawlerKnowledgeDocuments(baseId: string): Promise<Map<string, KnowledgeDocument>> {
  const existing = new Map<string, KnowledgeDocument>();
  let offset = 0;
  while (true) {
    const page = await api.knowledgeDocuments(baseId, false, undefined, offset);
    for (const document of page.items) {
      const folder = document.folder_path ?? "";
      if (folder !== "crawler" && !folder.startsWith("crawler/")) continue;
      if (!existing.has(document.name)) existing.set(document.name, document);
    }
    offset += page.items.length;
    if (!page.items.length || offset >= page.total) break;
  }
  return existing;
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
  const jobsError = useRef(false);
  const detailError = useRef(false);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [unavailable, setUnavailable] = useState(false);
  const [createOpen, setCreateOpen] = useState(false);
  const [preview, setPreview] = useState<{
    path: string;
    content: string;
    loading: boolean;
    html?: string;
  } | null>(null);
  const [previewMode, setPreviewMode] = useState<"code" | "preview">("code");
  const [knowledgeOpen, setKnowledgeOpen] = useState(false);
  const [knowledgeBases, setKnowledgeBases] = useState<KnowledgeBase[] | null>(null);
  const [knowledgeTargets, setKnowledgeTargets] = useState<CrawlFile[]>([]);
  const [knowledgeId, setKnowledgeId] = useState("");
  const [knowledgeBusy, setKnowledgeBusy] = useState(false);
  const [knowledgeProgress, setKnowledgeProgress] = useState<{done: number; total: number} | null>(null);

  const [urls, setUrls] = useState("");
  const [maxDepth, setMaxDepth] = useState("2");
  const [maxPages, setMaxPages] = useState("50");
  const [delay, setDelay] = useState("1");
  const [sameOrigin, setSameOrigin] = useState(true);
  const [respectRobots, setRespectRobots] = useState(true);
  const importableFiles = useMemo(
    () =>
      (detail?.files ?? []).filter(
        (file) => file.path.startsWith("pages/") && file.path.toLowerCase().endsWith(".txt"),
      ),
    [detail],
  );

  const loadJobs = useCallback(async () => {
    try {
      const page = await api.crawlJobs();
      setJobs(page.items);
      setUnavailable(false);
      jobsError.current = false;
      // 不自动选中第一条：详情由「查看」显式打开，避免点击后看不出反馈。
      setSelectedId((current) => (page.items.some((item) => item.id === current) ? current : ""));
    } catch (err) {
      if ((err as {status?: number}).status === 404) {
        setUnavailable(true);
        jobsError.current = false;
      } else if (!jobsError.current) {
        jobsError.current = true;
        onError(err);
      }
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
        detailError.current = false;
      } catch (err) {
        if ((err as {status?: number}).status === 404) {
          detailError.current = false;
        } else if (!detailError.current) {
          detailError.current = true;
          onError(err);
        }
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
    setPreviewMode("code");
    try {
      const content = await api.crawlFileText(jobId, file.path);
      let html: string | undefined;
      if (isHtmlFile(file.path)) {
        const page = detail?.pages?.find((item) => item.html_path === file.path);
        html = await buildHtmlPreview(file.path, content, null, page?.final_url || page?.url);
      }
      setPreview((current) =>
        current && current.path === file.path ? {...current, content, loading: false, html} : current,
      );
    } catch (err) {
      setPreview(null);
      onError(err);
    }
  }

  async function openKnowledgeImport(targets?: CrawlFile[]) {
    setKnowledgeOpen(true);
    setKnowledgeId("");
    setKnowledgeProgress(null);
    setKnowledgeBases(null);
    setKnowledgeTargets(targets ?? importableFiles);
    try {
      const result = await api.knowledgeBases();
      setKnowledgeBases(result.items);
    } catch (err) {
      onError(err);
      setKnowledgeBases([]);
    }
  }

  async function importToKnowledgeBase() {
    if (!selectedId || !knowledgeId || knowledgeBusy) return;
    const targets = knowledgeTargets;
    if (!targets.length) return;
    const jobId = selectedId;
    const baseId = knowledgeId;
    setKnowledgeBusy(true);
    setKnowledgeProgress({done: 0, total: targets.length});
    let existingDocuments: Map<string, KnowledgeDocument>;
    try {
      existingDocuments = await loadCrawlerKnowledgeDocuments(baseId);
    } catch (err) {
      setKnowledgeBusy(false);
      setKnowledgeProgress(null);
      onError(err);
      return;
    }
    let done = 0;
    let failed = 0;
    let updated = 0;
    for (const file of targets) {
      try {
        const content = await api.crawlFileText(jobId, file.path);
        if (content.trim()) {
          const {name, folderPath} = knowledgeDestination(file);
          const isHtml = /\.html?$/i.test(file.path);
          const upload = new File([content], name, {type: isHtml ? "text/html" : "text/plain"});
          const previous = existingDocuments.get(name);
          if (previous) {
            await api.replaceKnowledgeDocument(baseId, previous.id, upload);
            if ((previous.folder_path ?? "") !== folderPath) {
              await api.moveKnowledgeDocument(baseId, previous.id, folderPath);
            }
            updated += 1;
          } else if (isHtml) {
            await api.uploadKnowledgeDocument(baseId, upload, folderPath);
          } else {
            await api.addKnowledgeDocument(baseId, {name, content, folder_path: folderPath});
          }
        }
      } catch {
        failed += 1;
      }
      done += 1;
      setKnowledgeProgress({done, total: targets.length});
    }
    setKnowledgeBusy(false);
    setKnowledgeProgress(null);
    if (failed > 0) {
      useUi.getState().setError(t("导入完成：成功 {0} 个，失败 {1} 个", done - failed, failed));
      return;
    }
    setKnowledgeOpen(false);
    useUi
      .getState()
      .setNotice(
        updated > 0
          ? t("已更新 {0} 个文档，新增 {1} 个", updated, done - updated)
          : t("已将 {0} 个文档加入知识库", done),
      );
  }

  const polling = useMemo(
    () => jobs.some((job) => ACTIVE.includes(job.status)) || isActive(detail),
    [detail, jobs],
  );

  usePolling(
    async () => {
      await loadJobs();
      if (selectedId) await loadDetail(selectedId);
    },
    2000,
    polling,
  );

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
      width: 184,
      render: (value: string) => (
        <time className="crawler-time" dateTime={value}>
          {time(value, locale)}
        </time>
      ),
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
      width: 200,
      render: (_value, file) => (
        <Inline size={4} className="crawler-file-actions">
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
          <Button
            size="small"
            type="text"
            className="crawler-file-add"
            title={t("加入知识库")}
            aria-label={t("加入知识库")}
            icon={<BookPlus size={14} />}
            onClick={() => void openKnowledgeImport([file])}
          />
        </Inline>
      ),
    },
  ];

  return (
    <div className="workspace-page crawler-page" aria-busy={loading || undefined}>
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
            <Tabs
              className="crawler-detail-tabs"
              lazy
              size="small"
              defaultActiveKey="pages"
              items={[
                {
                  key: "pages",
                  label: `${t("页面记录")} (${detail.pages?.length ?? 0})`,
                  children: (
                    <div className="crawler-pages">
                      <Table
                        columns={pageColumns}
                        dataSource={detail.pages ?? []}
                        rowKey="url"
                        pagination={{pageSize: 8, pageSizeOptions: [8, 20, 50], client: true}}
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
                  ),
                },
                {
                  key: "logs",
                  label: t("抓取日志"),
                  children: <pre className="crawler-log">{detail.log_tail || t("暂无日志")}</pre>,
                },
                {
                  key: "files",
                  label: `${t("本地文件")} (${detail.files.length})`,
                  children: (
                    <div className="crawler-files-panel">
                      <div className="crawler-files-actions">
                        <Button
                          size="small"
                          icon={<BookPlus size={14} aria-hidden="true" />}
                          onClick={() => void openKnowledgeImport()}
                        >
                          {t("加入知识库")}
                        </Button>
                      </div>
                      <Table
                        columns={fileColumns}
                        dataSource={detail.files}
                        rowKey="path"
                        locale={{
                          emptyText: <Empty description={t("运行后这里会出现 HTML / 文本 / manifest")} />,
                        }}
                      />
                    </div>
                  ),
                },
              ]}
            />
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
        open={knowledgeOpen}
        onOpenChange={(open) => {
          if (!open && !knowledgeBusy) {
            setKnowledgeOpen(false);
            setKnowledgeProgress(null);
          }
        }}
        title={t("加入知识库")}
        closeLabel={t("关闭")}
        closeDisabled={knowledgeBusy}
      >
        {knowledgeBases === null ? (
          <p className="muted">{t("加载中…")}</p>
        ) : knowledgeBases.length ? (
          <div className="ui-dialog-form">
            <label>
              {t("目标知识库")}
              <Select
                value={knowledgeId}
                label={t("目标知识库")}
                disabled={knowledgeBusy}
                onChange={setKnowledgeId}
                options={[
                  {value: "", label: t("选择知识库")},
                  ...knowledgeBases.map((base) => ({value: base.id, label: base.name})),
                ]}
              />
            </label>
            <small className="muted">
              {knowledgeTargets.length
                ? t("将导入 {0} 个文件", knowledgeTargets.length)
                : t("没有可导入的文件")}
            </small>
            {knowledgeProgress && (
              <small className="muted">
                {t("正在导入 {0} / {1}", knowledgeProgress.done, knowledgeProgress.total)}
              </small>
            )}
            <div className="ui-dialog-actions">
              <Button disabled={knowledgeBusy} onClick={() => setKnowledgeOpen(false)}>
                {t("取消")}
              </Button>
              <Button
                variant="primary"
                loading={knowledgeBusy}
                disabled={!knowledgeId || knowledgeBusy || !knowledgeTargets.length}
                onClick={() => void importToKnowledgeBase()}
              >
                {t("开始导入")}
              </Button>
            </div>
          </div>
        ) : (
          <p className="muted">{t("暂无可选知识库")}</p>
        )}
      </Modal>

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
          <div className="crawler-preview">
            {!preview.loading && isHtmlFile(preview.path) && (
              <div className="crawler-preview-toolbar">
                <div className="crawler-view-toggle">
                  <UnstyledButton
                    type="button"
                    className={previewMode === "code" ? "is-active" : ""}
                    aria-pressed={previewMode === "code"}
                    onClick={() => setPreviewMode("code")}
                  >
                    <Code2 size={13} aria-hidden="true" /> {t("代码")}
                  </UnstyledButton>
                  <UnstyledButton
                    type="button"
                    className={previewMode === "preview" ? "is-active" : ""}
                    aria-pressed={previewMode === "preview"}
                    onClick={() => setPreviewMode("preview")}
                  >
                    <Eye size={13} aria-hidden="true" /> {t("预览")}
                  </UnstyledButton>
                </div>
              </div>
            )}
            <div className="crawler-file-preview">
              {preview.loading ? (
                <div className="crawler-drawer-loading">{t("加载中…")}</div>
              ) : isHtmlFile(preview.path) && previewMode === "preview" ? (
                preview.html ? (
                  <iframe
                    className="crawler-preview-frame"
                    title={`${preview.path} · ${t("预览")}`}
                    sandbox="allow-scripts allow-popups"
                    srcDoc={preview.html}
                  />
                ) : (
                  <div className="crawler-drawer-loading">{t("加载中…")}</div>
                )
              ) : (
                <Suspense fallback={<div className="crawler-drawer-loading">{t("加载中…")}</div>}>
                  <WorkspaceFileEditor
                    value={formatPreviewContent(preview.path, preview.content)}
                    language={workspaceLanguage(preview.path)}
                    wordWrap
                  />
                </Suspense>
              )}
            </div>
          </div>
        )}
      </Modal>
    </div>
  );
}
