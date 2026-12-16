import type {TagColor} from "@prism/ui";
import {
  Collapsible as ShadCollapsible,
  CollapsibleContent as ShadCollapsibleContent,
  CollapsibleTrigger as ShadCollapsibleTrigger,
} from "@prism/ui";
import {useCallback, useEffect, useState} from "react";
import {Alert, Button, Card, Descriptions, Empty, Space, Table, Tag, Typography, Upload} from "@prism/ui";
import type {TableColumnsType, UploadProps} from "@prism/ui";
import {Download, HardDriveDownload, RefreshCw, Upload as UploadIcon} from "lucide-react";
import {backupApi, type BackupImportResult} from "../../api";
import type {BackupRun, BackupSchedule} from "../../types";
import {usePreferences} from "../../preferences/Preferences";
import {time} from "../../shared/format";
import "./backup.css";

const labels: Readonly<Record<string, string>> = {
  agents: "Agent",
  skills: "技能",
  tools: "工具",
  policy_rules: "策略规则",
  conversations: "会话",
  messages: "消息",
  memories: "记忆",
  knowledge_bases: "知识库",
  knowledge_documents: "文档",
  cron_jobs: "定时任务",
};

const RUN_STATUS: Record<string, {label: string; color: TagColor}> = {
  pending: {label: "排队中", color: "default"},
  running: {label: "进行中", color: "processing"},
  succeeded: {label: "成功", color: "success"},
  failed: {label: "失败", color: "error"},
};

const TRIGGER_LABEL: Record<string, string> = {manual: "手动", scheduled: "自动"};

function formatBytes(value: number | null): string {
  if (value === null) return "—";
  if (value < 1024) return `${value} B`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`;
  return `${(value / 1024 / 1024).toFixed(2)} MB`;
}

interface Props {
  tenantId: string;
  onError: (error: unknown) => void;
  onRestored: () => void;
}

/**
 * 备份与恢复。
 *
 * 两条路径刻意并存：
 * - **导出 JSON**：塞进响应体，人拿走（迁移环境、留档）；
 * - **落盘快照**：写到存储后端（本地目录或远端 WebDAV），机器留存。
 *
 * 自动备份的参数只来自服务端环境变量（cron 是进程级的，不由租户决定），
 * 所以这里只**展示**排期，不提供写入；要改排期就改 `.env` 并重启。
 */
export function BackupPanel({tenantId, onError, onRestored}: Props) {
  const {t, language} = usePreferences();
  const [file, setFile] = useState<File | null>(null);
  const [confirming, setConfirming] = useState(false);
  const [operation, setOperation] = useState<"download" | "restore" | "snapshot" | null>(null);
  const [result, setResult] = useState<BackupImportResult | null>(null);
  const [schedule, setSchedule] = useState<BackupSchedule | null>(null);
  const [runs, setRuns] = useState<BackupRun[]>([]);
  const [runCount, setRunCount] = useState(0);
  const [files, setFiles] = useState<string[]>([]);
  const [runsLoading, setRunsLoading] = useState(true);
  const number = new Intl.NumberFormat(language);
  const categories = result
    ? [...new Set([...Object.keys(result.created), ...Object.keys(result.skipped)])]
    : [];

  const reloadRuns = useCallback(async () => {
    setRunsLoading(true);
    try {
      const [page, stored, scheduleState] = await Promise.all([
        backupApi.runs(10, 0),
        backupApi.files(),
        backupApi.schedule(),
      ]);
      setRuns(page.items);
      setRunCount(page.total);
      setFiles(stored.items.map((item) => item.key));
      setSchedule(scheduleState);
    } catch (error) {
      // 调度状态 / 记录读不到不影响「导出」这条主路径，交给全局提示即可。
      onError(error);
    } finally {
      setRunsLoading(false);
    }
  }, [onError]);

  useEffect(() => {
    void reloadRuns();
  }, [reloadRuns]);

  async function download() {
    setOperation("download");
    try {
      await backupApi.download();
    } catch (error) {
      onError(error);
    } finally {
      setOperation(null);
    }
  }

  async function snapshot() {
    setOperation("snapshot");
    try {
      await backupApi.snapshot();
      await reloadRuns();
    } catch (error) {
      onError(error);
    } finally {
      setOperation(null);
    }
  }

  async function restore() {
    if (!file || !confirming || operation) return;
    setConfirming(false);
    setOperation("restore");
    setResult(null);
    try {
      setResult(await backupApi.restore(file));
      setFile(null);
      onRestored();
    } catch (error) {
      onError(error);
    } finally {
      setOperation(null);
    }
  }

  const uploadProps: UploadProps = {
    accept: ".json,application/json",
    multiple: false,
    showUploadList: false,
    disabled: operation !== null,
    beforeUpload: (next) => {
      setFile(next as File);
      setConfirming(false);
      setResult(null);
      return false;
    },
  };

  const columns: TableColumnsType<{category: string; created: number; skipped: number}> = [
    {
      title: t("类型"),
      dataIndex: "category",
      key: "category",
      render: (value: string) => t(labels[value] ?? value),
    },
    {
      title: t("新增"),
      dataIndex: "created",
      key: "created",
      width: 100,
      render: (value: number) => number.format(value),
    },
    {
      title: t("跳过"),
      dataIndex: "skipped",
      key: "skipped",
      width: 100,
      render: (value: number) => number.format(value),
    },
  ];

  const runColumns: TableColumnsType<BackupRun> = [
    {
      title: t("时间"),
      dataIndex: "created_at",
      key: "created_at",
      width: 170,
      render: (value: string | null) => (value ? time(value, language) : "—"),
    },
    {
      title: t("触发"),
      dataIndex: "trigger",
      key: "trigger",
      width: 80,
      render: (value: string) => t(TRIGGER_LABEL[value] ?? value),
    },
    {
      title: t("状态"),
      dataIndex: "status",
      key: "status",
      width: 100,
      render: (value: string) => {
        const meta = RUN_STATUS[value] ?? {label: value, color: "default"};
        return <Tag color={meta.color}>{t(meta.label)}</Tag>;
      },
    },
    {
      title: t("大小"),
      dataIndex: "size_bytes",
      key: "size_bytes",
      width: 100,
      render: (value: number | null) => formatBytes(value),
    },
    {
      title: t("位置 / 错误"),
      key: "detail",
      render: (_, run) =>
        run.status === "failed" ? (
          <Typography.Text type="danger">{run.error ?? "—"}</Typography.Text>
        ) : (
          <Typography.Text code type="secondary">
            {run.storage_key ?? "—"}
          </Typography.Text>
        ),
    },
  ];

  const rows = categories.map((category) => ({
    category,
    created: result?.created[category] ?? 0,
    skipped: result?.skipped[category] ?? 0,
  }));

  const snapshotCard = (
    <Card
      size="small"
      title={t("落盘备份")}
      extra={
        <Button
          type="primary"
          icon={<HardDriveDownload size={16} />}
          loading={operation === "snapshot"}
          disabled={operation !== null}
          onClick={() => void snapshot()}
        >
          {t("立即备份到存储")}
        </Button>
      }
    >
      <Typography.Paragraph type="secondary">
        {t("把备份写到服务端的存储后端（本地目录或远端 WebDAV），用于机器留存。")}
      </Typography.Paragraph>
      {schedule && (
        <Descriptions
          size="small"
          column={2}
          items={[
            {
              key: "enabled",
              label: t("自动备份"),
              children: (
                <Tag color={schedule.enabled ? "success" : "default"}>
                  {schedule.enabled ? t("已启用") : t("未启用")}
                </Tag>
              ),
            },
            {
              key: "cron",
              label: t("排期（UTC）"),
              children: (
                <Space size={4}>
                  <Typography.Text code>{schedule.cron || "—"}</Typography.Text>
                  {!schedule.cron_valid && <Tag color="error">{t("表达式非法")}</Tag>}
                </Space>
              ),
            },
            {
              key: "next",
              label: t("下次执行"),
              children:
                schedule.enabled && schedule.next_run_at ? time(schedule.next_run_at, language) : t("—"),
            },
            {
              key: "retention",
              label: t("保留份数"),
              children: schedule.retention > 0 ? number.format(schedule.retention) : t("不限"),
            },
            {
              key: "backend",
              label: t("存储后端"),
              children: (
                <Space size={4}>
                  <Typography.Text code>{schedule.storage_backend || "—"}</Typography.Text>
                  {schedule.remote && <Tag color="processing">{t("远端")}</Tag>}
                </Space>
              ),
            },
          ]}
        />
      )}
      {schedule && !schedule.enabled && (
        <details className="backup-schedule-help">
          <summary>{t("自动备份未启用。")}</summary>
          <p>
            {t(
              "在服务端 .env 里设置 BACKUP_SCHEDULE_ENABLED=true 后重启即可，排期由 BACKUP_SCHEDULE_CRON 控制。",
            )}
          </p>
        </details>
      )}
    </Card>
  );

  const historyCard = (
    <Card
      size="small"
      title={`${t("执行记录")} · ${number.format(runCount)}`}
      extra={
        <Button
          icon={<RefreshCw size={16} />}
          disabled={operation !== null || runsLoading}
          onClick={() => void reloadRuns()}
        >
          {t("刷新记录")}
        </Button>
      }
    >
      <Table<BackupRun>
        rowKey="id"
        size="small"
        columns={runColumns}
        dataSource={runs}
        loading={runsLoading ? "skeleton" : false}
        pagination={false}
        scroll={{x: 640}}
        locale={{
          emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t("还没有备份记录。")} />,
        }}
      />

      {files.length > 0 && (
        <ShadCollapsible className="backup-files">
          <ShadCollapsibleTrigger>
            {t("存储中的备份文件")} · {number.format(files.length)}
          </ShadCollapsibleTrigger>
          <ShadCollapsibleContent>
            <ul>
              {files.map((key) => (
                <li key={key}>
                  <Typography.Text code>{key}</Typography.Text>
                </li>
              ))}
            </ul>
          </ShadCollapsibleContent>
        </ShadCollapsible>
      )}
    </Card>
  );

  return (
    <section className="backup-panel" aria-label={t("备份与恢复")} aria-busy={operation !== null}>
      <div className="backup-transfer-grid">
        <Card size="small" title={t("下载 JSON 备份")}>
          <Typography.Paragraph type="secondary">
            {t("备份当前租户的配置与内容。API Key、运行记录和审计日志不包含在备份中。")}
          </Typography.Paragraph>
          <Button
            icon={<Download size={16} />}
            onClick={() => void download()}
            loading={operation === "download"}
            disabled={operation !== null}
          >
            {t(operation === "download" ? "正在生成备份…" : "下载 JSON 备份")}
          </Button>
        </Card>
        <Card size="small" title={t("恢复备份")}>
          <Typography.Paragraph type="secondary">{t("选择 JSON 备份文件")}</Typography.Paragraph>
          <Space wrap>
            <Upload {...uploadProps}>
              <Button icon={<UploadIcon size={16} />} disabled={operation !== null}>
                {t("选择文件")}
              </Button>
            </Upload>
            {file && <Typography.Text type="secondary">{file.name}</Typography.Text>}
            <Button disabled={!file || operation !== null || confirming} onClick={() => setConfirming(true)}>
              {t(operation === "restore" ? "正在导入…" : "恢复备份")}
            </Button>
          </Space>
          {confirming && file && (
            <Alert
              className="backup-confirmation"
              type="warning"
              showIcon
              message={t("确认导入备份")}
              description={t(
                "将「{0}」合并到租户「{1}」。同名技能与工具会跳过，导入的定时任务可能在之后执行。",
                file.name,
                tenantId,
              )}
              action={
                <Space direction="vertical">
                  <Button type="primary" size="small" onClick={() => void restore()}>
                    {t("确认导入")}
                  </Button>
                  <Button size="small" onClick={() => setConfirming(false)}>
                    {t("取消")}
                  </Button>
                </Space>
              }
            />
          )}

          {result && (
            <div>
              <Alert type="success" showIcon style={{marginTop: 12}} message={t("备份导入完成。")} />
              {rows.length > 0 && (
                <Table
                  rowKey="category"
                  size="small"
                  style={{marginTop: 12}}
                  columns={columns}
                  dataSource={rows}
                  pagination={false}
                  scroll={{x: 320}}
                />
              )}
            </div>
          )}
        </Card>
      </div>
      {snapshotCard}
      {historyCard}
    </section>
  );
}
