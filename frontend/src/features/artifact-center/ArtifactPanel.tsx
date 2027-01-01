import {WordPreview} from "./word/preview/WordPreview";
import {RunFilePreview} from "../chat/messages/RunEvidence";
import {useCallback, useEffect, useState} from "react";
import {
  CopyButton,
  Button,
  Card,
  Empty,
  Input,
  Modal,
  Pagination,
  Select,
  Inline,
  Table,
  Tag,
  Tooltip,
  Text,
} from "@prism/ui";
import type {TableColumnsType, TagColor} from "@prism/ui";
import {Archive, CircleHelp, Download, Eye, RefreshCw} from "lucide-react";
import {api, downloadArtifact} from "../../api";
import {WordStudioButton} from "./studio/WordStudioButton";
import {MindMapButton} from "./studio/MindMapButton";
import {ExcelStudioButton} from "./studio/ExcelStudioButton";
import type {Artifact, SensitivityLevel} from "../../types";
import {fileSize, time} from "../../shared/format";
import {usePreferences} from "../../preferences/Preferences";
import {VisibleWatermark} from "@shared/app/VisibleWatermark";
import {ArtifactImage} from "@shared/media/ArtifactImage";
import {artifactFilename, isImageArtifact} from "@shared/media/artifactMedia";

const SENSITIVITY_COLOR: Record<SensitivityLevel, TagColor> = {
  L1: "success",
  L2: "blue",
  L3: "warning",
  L4: "error",
};

const DEFAULT_PAGE_SIZE = 20;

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
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(DEFAULT_PAGE_SIZE);
  const [toolName, setToolName] = useState("");
  const [runId, setRunId] = useState("");
  const [levelFilter, setLevelFilter] = useState<"" | SensitivityLevel>("");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [focused, setFocused] = useState(initialFocus);
  const [preview, setPreview] = useState<{
    id: string;
    filename: string;
    markdown: string;
    level?: SensitivityLevel;
  } | null>(null);
  const [deck, setDeck] = useState<Artifact | null>(null);
  const [previewing, setPreviewing] = useState(false);
  const [imagePreview, setImagePreview] = useState<Artifact | null>(null);
  const shown = focused ? [focused, ...items.filter((item) => item.id !== focused.id)] : items;
  // 级别筛选在客户端做：当前页内过滤，没必要为它加一个接口参数。
  const filtered = levelFilter ? shown.filter((item) => item.sensitivity === levelFilter) : shown;

  const reload = useCallback(async () => {
    setBusy(true);
    try {
      const result = await api.artifacts({
        tool_name: toolName.trim() || undefined,
        run_id: runId.trim() || undefined,
        limit: pageSize,
        offset: (page - 1) * pageSize,
      });
      setItems(result.items);
      setTotal(result.total);
      // 当前页被删空或筛选后越界时，退回最后一个有效页。
      const lastPage = Math.max(1, Math.ceil(result.total / pageSize));
      if (page > lastPage) setPage(lastPage);
    } catch (err) {
      onError(err);
    } finally {
      setLoading(false);
      setBusy(false);
    }
  }, [toolName, runId, page, pageSize, onError]);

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

  function previewable(item: Artifact) {
    return /\.(docx|pptx|md|markdown|html?)$/i.test(item.path);
  }

  async function openPreview(item: Artifact) {
    if (/\.(pptx|md|markdown|html?)$/i.test(item.path)) return setDeck(item);
    setPreviewing(true);
    try {
      const result = await api.artifactPreview(item.id);
      setPreview({
        id: item.id,
        filename: result.filename,
        markdown: result.markdown,
        level: item.sensitivity,
      });
    } catch (err) {
      onError(err);
    } finally {
      setPreviewing(false);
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
        value ? <Tag color={SENSITIVITY_COLOR[value]}>{value}</Tag> : <span className="muted">—</span>,
    },
    {
      title: t("大小"),
      dataIndex: "size_bytes",
      key: "size_bytes",
      width: 90,
      render: (value: number) => <Text type="secondary">{fileSize(value)}</Text>,
    },
    {
      title: t("生成时间"),
      dataIndex: "created_at",
      key: "created_at",
      width: 170,
      render: (value: string) => <Text type="secondary">{time(value, language)}</Text>,
    },
    {
      title: t("产物 ID"),
      dataIndex: "id",
      key: "id",
      width: 120,
      render: (value: string) => (
        <Tooltip title={value}>
          <Text code>{value.slice(0, 8)}</Text>
        </Tooltip>
      ),
    },
    {
      title: t("操作"),
      key: "actions",
      width: 320,
      align: "right",
      render: (_, item) => (
        <Inline size={8} className="artifact-actions">
          <Button
            size="small"
            icon={<Download size={14} aria-hidden="true" />}
            onClick={() => void download(item)}
          >
            {t("下载")}
          </Button>
          {isImageArtifact(item.path) && (
            <Button
              size="small"
              icon={<Eye size={14} aria-hidden="true" />}
              onClick={() => setImagePreview(item)}
            >
              {t("预览")}
            </Button>
          )}
          {/\.docx$/i.test(item.path) && <WordStudioButton id={item.id} edit />}
          {/\.mindmap\.json$/i.test(item.path) && <MindMapButton id={item.id} />}
          {/\.xlsx$/i.test(item.path) && <ExcelStudioButton id={item.id} />}
          {previewable(item) && (
            <Button
              size="small"
              icon={<Eye size={14} aria-hidden="true" />}
              loading={previewing}
              onClick={() => void openPreview(item)}
            >
              {t("预览")}
            </Button>
          )}
          <CopyButton value={item.id} label={t("复制 ID")} size="small" onError={onError} />
        </Inline>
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
              setPage(1);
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
              setPage(1);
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
            loading={loading ? "skeleton" : false}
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
        {total > 0 && (
          <Pagination
            current={page}
            pageSize={pageSize}
            total={total}
            showTotal={(count) => `${t("共")} ${count} ${t("个")}`}
            onChange={(nextPage, nextSize) => {
              if (nextSize !== pageSize) {
                setPageSize(nextSize);
                setPage(1);
                return;
              }
              setPage(nextPage);
            }}
          />
        )}
      </Card>

      {deck && (
        <RunFilePreview id={deck.id} filename={artifactFilename(deck.path)} close={() => setDeck(null)} />
      )}
      <Modal
        open={preview !== null}
        onCancel={() => setPreview(null)}
        footer={null}
        width={860}
        title={preview?.filename}
      >
        <div className="watermark-host">
          {preview && <WordPreview key={preview.id} {...preview} />}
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
            <VisibleWatermark scope={imagePreview.path} level={imagePreview.sensitivity ?? null} />
          </div>
        )}
      </Modal>
    </div>
  );
}
