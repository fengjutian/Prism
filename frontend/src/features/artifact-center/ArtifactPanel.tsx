import {useCallback, useEffect, useState} from "react";
import {
  Button,
  Card,
  Empty,
  Input,
  Modal,
  Select,
  Space,
  Table,
  Tag,
  Tooltip,
  Typography,
} from "../../shared/ui/kit";
import type {TableColumnsType} from "../../shared/ui/kit";
import {Archive, CircleHelp, RefreshCw} from "lucide-react";
import {api, downloadArtifact} from "../../api";
import type {Artifact, SensitivityLevel} from "../../types";
import {fileSize, time} from "../../shared/format";
import {usePreferences} from "../../preferences/Preferences";
import {VisibleWatermark} from "../../shared/ui/VisibleWatermark";
import {ArtifactImage} from "../../shared/ui/ArtifactImage";
import {artifactFilename, isImageArtifact} from "../../shared/artifactMedia";

export function ArtifactPanel({
  onError,
  initialFocus,
}: {
  onError: (err: unknown) => void;
  initialFocus: Artifact | null;
}) {
  const {t, language} = usePreferences();
  const [items, setItems] = useState<Artifact[]>([]);
  const [total, setTotal] = useState(0);
  const [toolName, setToolName] = useState("");
  const [runId, setRunId] = useState("");
  const [levelFilter, setLevelFilter] = useState<"" | SensitivityLevel>("");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [copied, setCopied] = useState("");
  const [focused, setFocused] = useState(initialFocus);
  const [preview, setPreview] = useState<{
    filename: string;
    markdown: string;
    level?: SensitivityLevel;
  } | null>(null);
  const [previewing, setPreviewing] = useState(false);
  const [imagePreview, setImagePreview] = useState<Artifact | null>(null);
  const shown = focused ? [focused, ...items.filter((item) => item.id !== focused.id)] : items;
  // 级别筛选在客户端做：一页最多 100 条，没必要为它加一个接口参数。
  const filtered = levelFilter ? shown.filter((item) => item.sensitivity === levelFilter) : shown;

  const reload = useCallback(async () => {
    setBusy(true);
    try {
      const page = await api.artifacts({
        tool_name: toolName.trim() || undefined,
        run_id: runId.trim() || undefined,
        limit: 100,
      });
      setItems(page.items);
      setTotal(page.total);
    } catch (err) {
      onError(err);
    } finally {
      setLoading(false);
      setBusy(false);
    }
  }, [toolName, runId, onError]);

  useEffect(() => {
    void reload();
  }, [reload]);

  async function download(item: Artifact) {
    try {
      await downloadArtifact(item.id, artifactFilename(item.path));
    } catch (err) {
      onError(err);
    }
  }

  /** 只有 Word 文档能预览成 Markdown——服务端目前只支持 docx。 */
  function previewable(item: Artifact) {
    return item.path.toLowerCase().endsWith(".docx");
  }

  async function openPreview(item: Artifact) {
    setPreviewing(true);
    try {
      const result = await api.artifactPreview(item.id);
      setPreview({filename: result.filename, markdown: result.markdown, level: item.sensitivity});
    } catch (err) {
      onError(err);
    } finally {
      setPreviewing(false);
    }
  }

  async function copyId(item: Artifact) {
    try {
      if (!navigator.clipboard) throw new Error(t("当前环境不支持剪贴板"));
      await navigator.clipboard.writeText(item.id);
      setCopied(item.id);
      setTimeout(() => setCopied((current) => (current === item.id ? "" : current)), 1500);
    } catch (err) {
      onError(err);
    }
  }

  const columns: TableColumnsType<Artifact> = [
    {
      title: t("路径"),
      dataIndex: "path",
      key: "path",
      render: (value: string, item) => (
        <span>
          {focused?.id === item.id && (
            <Tag color="processing" style={{marginInlineEnd: 6}}>
              {t("搜索命中")}
            </Tag>
          )}
          {value}
        </span>
      ),
    },
    {title: t("工具"), dataIndex: "tool_name", key: "tool_name", width: 130},
    {
      title: t("级别"),
      dataIndex: "sensitivity",
      key: "sensitivity",
      width: 80,
      render: (value: SensitivityLevel | undefined) =>
        value ? (
          <Tag color={value === "L4" ? "error" : value === "L3" ? "warning" : "default"}>{value}</Tag>
        ) : (
          <span className="muted">—</span>
        ),
    },
    {
      title: t("大小"),
      dataIndex: "size_bytes",
      key: "size_bytes",
      width: 90,
      render: (value: number) => <Typography.Text type="secondary">{fileSize(value)}</Typography.Text>,
    },
    {
      title: t("生成时间"),
      dataIndex: "created_at",
      key: "created_at",
      width: 170,
      render: (value: string) => <Typography.Text type="secondary">{time(value, language)}</Typography.Text>,
    },
    {
      title: t("产物 ID"),
      dataIndex: "id",
      key: "id",
      width: 120,
      render: (value: string) => (
        <Tooltip title={value}>
          <Typography.Text code>{value.slice(0, 8)}</Typography.Text>
        </Tooltip>
      ),
    },
    {
      title: t("操作"),
      key: "actions",
      width: 170,
      align: "right",
      render: (_, item) => (
        <Space size={4}>
          <Button size="small" onClick={() => void download(item)}>
            {t("下载")}
          </Button>
          {isImageArtifact(item.path) && (
            <Button size="small" onClick={() => setImagePreview(item)}>
              {t("预览")}
            </Button>
          )}
          {previewable(item) && (
            <Button size="small" loading={previewing} onClick={() => void openPreview(item)}>
              {t("预览")}
            </Button>
          )}
          <Button size="small" onClick={() => void copyId(item)}>
            {copied === item.id ? t("已复制") : t("复制 ID")}
          </Button>
        </Space>
      ),
    },
  ];

  return (
    <div className="workspace-page artifacts-page">
      <Card size="small" className="artifacts-page-card">
        <div className="artifact-toolbar">
          <Input
            aria-label={t("工具名")}
            value={toolName}
            placeholder={t("工具名")}
            allowClear
            onChange={(event) => {
              setFocused(null);
              setToolName(event.target.value);
            }}
          />
          <Input
            aria-label={t("运行 ID")}
            value={runId}
            placeholder={t("运行 ID")}
            allowClear
            onChange={(event) => {
              setFocused(null);
              setRunId(event.target.value);
            }}
          />
          <Select
            style={{width: 150}}
            value={levelFilter}
            allowClear
            placeholder={t("全部级别")}
            onChange={(value) => setLevelFilter((value as "" | SensitivityLevel) ?? "")}
            options={[
              {value: "L1", label: "L1"},
              {value: "L2", label: "L2"},
              {value: "L3", label: "L3"},
              {value: "L4", label: "L4"},
            ]}
          />
          <Button
            icon={<RefreshCw className="workspace-tab-icon" aria-hidden="true" />}
            onClick={() => void reload()}
            disabled={busy || loading}
          >
            {t("刷新")}
          </Button>
          <Tag className="artifact-total">
            {t("共")} {total} {t("个")}
          </Tag>
          <Tooltip
            title={
              <>
                {t("产物来自隔离执行器。想把它喂给下一次执行，就复制这里的 id， 填进工具声明的输入参数（")}
                <code>config.inputs</code> {t("里的")} <code>argument</code>）。
              </>
            }
            trigger={["hover", "focus", "click"]}
          >
            <Button
              type="text"
              aria-label={t("产物使用说明")}
              icon={<CircleHelp className="workspace-tab-icon" aria-hidden="true" />}
            />
          </Tooltip>
        </div>
        {shown.length || loading ? (
          <Table<Artifact>
            rowKey="id"
            size="small"
            columns={columns}
            dataSource={filtered}
            loading={loading}
            pagination={false}
            scroll={{x: 760}}
          />
        ) : (
          <Empty
            className="artifact-empty"
            image={<Archive size={36} strokeWidth={1.5} aria-hidden="true" />}
            description={t(
              toolName.trim() || runId.trim()
                ? "没有符合筛选条件的产物。"
                : "隔离执行器生成的文件会显示在这里。",
            )}
          />
        )}
      </Card>

      <Modal
        open={preview !== null}
        onCancel={() => setPreview(null)}
        footer={null}
        width={860}
        title={preview?.filename}
      >
        <div className="watermark-host">
          <Typography.Paragraph type="secondary">
            {t("Word 文档已转成 Markdown（不保留图片与版面）。")}
          </Typography.Paragraph>
          <pre
            style={{
              maxHeight: "60vh",
              overflow: "auto",
              whiteSpace: "pre-wrap",
              wordBreak: "break-word",
              margin: 0,
              fontSize: 13,
            }}
          >
            {preview?.markdown}
          </pre>
          <VisibleWatermark scope={preview?.filename ?? ""} level={preview?.level} />
        </div>
      </Modal>

      <Modal
        open={imagePreview !== null}
        onCancel={() => setImagePreview(null)}
        footer={null}
        width={960}
        title={imagePreview ? artifactFilename(imagePreview.path) : ""}
      >
        {imagePreview && (
          <div className="watermark-host">
            <ArtifactImage artifact={imagePreview} />
            <VisibleWatermark
              scope={imagePreview.path}
              level={imagePreview.sensitivity ?? null}
            />
          </div>
        )}
      </Modal>
    </div>
  );
}
