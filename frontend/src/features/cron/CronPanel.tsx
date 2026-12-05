import {useCallback, useEffect, useRef, useState} from "react";
import {Button, Card, Empty, Input, Modal, Select, Space, Table, Tag, Tooltip} from "../../shared/ui/kit";
import type {TableColumnsType} from "../../shared/ui/kit";
import {PauseCircle, PlayCircle, Trash2} from "lucide-react";
import {api} from "../../api";
import type {Agent, CronJob} from "../../types";
import {time} from "../../shared/format";
import {usePreferences} from "../../preferences/Preferences";

export function CronPanel({agents, onError}: {agents: Agent[]; onError: (err: unknown) => void}) {
  const {t, language} = usePreferences();
  const [agentId, setAgentId] = useState(agents[0]?.id ?? "");
  const [jobs, setJobs] = useState<CronJob[]>([]);
  const [loading, setLoading] = useState(Boolean(agentId));
  const [createOpen, setCreateOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [name, setName] = useState(t("每日汇报"));
  const [prompt, setPrompt] = useState(t("用三句话总结今天的进展。"));
  const [schedule, setSchedule] = useState("0 9 * * *");
  const loadVersion = useRef(0);

  useEffect(() => {
    if (!agentId && agents[0]) setAgentId(agents[0].id);
  }, [agentId, agents]);

  const reload = useCallback(async () => {
    if (!agentId) return;
    const version = ++loadVersion.current;
    setLoading(true);
    try {
      const {items} = await api.cronJobs(agentId);
      if (version === loadVersion.current) setJobs(items);
    } catch (err) {
      if (version === loadVersion.current) onError(err);
    } finally {
      if (version === loadVersion.current) setLoading(false);
    }
  }, [agentId, onError]);

  useEffect(() => {
    void reload();
  }, [reload]);

  async function create() {
    if (!agentId || !prompt.trim() || !schedule.trim()) return;
    setBusy(true);
    try {
      await api.createCronJob(agentId, {
        name: name.trim() || "scheduled job",
        prompt: prompt.trim(),
        schedule: schedule.trim(),
      });
      setCreateOpen(false);
      await reload();
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  async function toggle(job: CronJob) {
    setBusy(true);
    try {
      await api.updateCronJob(job.id, {enabled: !job.enabled});
      await reload();
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  async function runNow(job: CronJob) {
    setBusy(true);
    try {
      await api.runCronJobNow(job.id);
      await reload();
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  async function remove(job: CronJob) {
    setBusy(true);
    try {
      await api.deleteCronJob(job.id);
      await reload();
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  const columns: TableColumnsType<CronJob> = [
    {title: t("名称"), dataIndex: "name", key: "name", ellipsis: true},
    {
      title: t("表达式"),
      dataIndex: "schedule",
      key: "schedule",
      width: 110,
      render: (value: string) => <code>{value}</code>,
    },
    {
      title: t("下次执行"),
      dataIndex: "next_run_at",
      key: "next_run_at",
      width: 150,
      render: (value: string) => <span className="muted small">{time(value, language)}</span>,
    },
    {
      title: t("上次状态"),
      dataIndex: "last_status",
      key: "last_status",
      width: 96,
      render: (value: string | null) =>
        value ? (
          <Tag color={value === "succeeded" ? "success" : "error"}>{value}</Tag>
        ) : (
          <Tag>{t("未执行")}</Tag>
        ),
    },
    {
      title: t("操作"),
      key: "actions",
      width: 112,
      align: "right",
      render: (_, job) => (
        <Space size={0}>
          <Tooltip title={t("立即执行")}>
            <Button
              size="small"
              type="text"
              icon={<PlayCircle size={16} />}
              aria-label={t("立即执行")}
              disabled={busy}
              onClick={() => void runNow(job)}
            />
          </Tooltip>
          <Tooltip title={job.enabled ? t("停用") : t("启用")}>
            <Button
              size="small"
              type="text"
              icon={job.enabled ? <PauseCircle size={16} /> : <PlayCircle size={16} />}
              aria-label={job.enabled ? t("停用") : t("启用")}
              disabled={busy}
              onClick={() => void toggle(job)}
            />
          </Tooltip>
          <Tooltip title={t("删除")}>
            <Button
              size="small"
              type="text"
              danger
              icon={<Trash2 size={16} />}
              aria-label={t("删除")}
              disabled={busy}
              onClick={() => void remove(job)}
            />
          </Tooltip>
        </Space>
      ),
    },
  ];

  return (
    <div className="workspace-page cron-page">
      <Card
        size="small"
        title={t("定时任务")}
        extra={
          <Button type="primary" disabled={!agentId || busy} onClick={() => setCreateOpen(true)}>
            {t("新建定时任务")}
          </Button>
        }
      >
        <Space wrap style={{marginBottom: 12}}>
          <Select
            value={agentId}
            disabled={busy}
            onChange={(value) => {
              if (value === agentId) return;
              loadVersion.current++;
              setJobs([]);
              setAgentId(value);
            }}
            style={{width: 220}}
            aria-label={t("选择 Agent")}
            placeholder={t("选择 Agent")}
            options={agents.map((item) => ({value: item.id, label: item.name}))}
          />
          <span className="muted">{t("由服务端调度循环触发，进程停止则不会执行")}</span>
        </Space>
        <Table<CronJob>
          rowKey="id"
          size="small"
          columns={columns}
          dataSource={jobs}
          loading={loading}
          pagination={false}
          scroll={{x: 600}}
          locale={{
            emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t("还没有定时任务。")} />,
          }}
        />
      </Card>
      <Modal
        open={createOpen}
        title={t("新建定时任务")}
        footer={null}
        onCancel={() => {
          if (!busy) setCreateOpen(false);
        }}
      >
        <div className="stack">
          <Input value={name} onChange={(event) => setName(event.target.value)} placeholder={t("任务名称")} />
          <Input
            value={schedule}
            onChange={(event) => setSchedule(event.target.value)}
            placeholder={t("cron 表达式，例如 0 9 * * *")}
          />
          <Input.TextArea
            rows={3}
            value={prompt}
            onChange={(event) => setPrompt(event.target.value)}
            placeholder={t("每次执行时发给 Agent 的提示词")}
          />
          <small className="muted">
            {t("5 段 cron（分 时 日 月 周），按 UTC 解释；也支持 @daily / @hourly。")}
          </small>
          <Button
            type="primary"
            disabled={busy || !prompt.trim() || !schedule.trim()}
            onClick={() => void create()}
          >
            {t("创建任务")}
          </Button>
        </div>
      </Modal>
    </div>
  );
}
