import {
  Button,
  Card,
  Checkbox,
  Disclosure,
  DisclosureSummary,
  downloadText,
  Input,
  Modal,
  Select,
  Tag,
} from "@prism/ui";
import {useEffect, useState} from "react";
import {request} from "../../api";
import {usePreferences} from "../../preferences/Preferences";
import {useWorkspace} from "../../stores/workspace";
import type {Suite, Version} from "./evalLibrary";
import {EvaluationTrends} from "./EvaluationTrends";
import {EvaluationAlerts} from "./EvaluationAlerts";

type Shared = {id: string; name: string; count: number};
type Job = {
  id: string;
  agent_id: string;
  suite_id: string;
  threshold: number;
  created_at: string;
  status: string;
  next_at: string | null;
  schedule: string | null;
  gate: boolean;
  can_cancel: boolean;
  results: {name: string; failures: string[]; ms: number | null; runId?: string; model?: string | null}[];
};
const root = "/evaluations";
export function SharedEvaluations({version, onDraft}: {version?: Version; onDraft?: (json: string) => void}) {
  const {t, language} = usePreferences();
  const agents = useWorkspace((s) => s.agents);
  const [suites, list] = useState<Shared[]>([]);
  const [jobs, load] = useState<Job[]>([]);
  const [selected, select] = useState("");
  const [preview, show] = useState<Suite>();
  const [target, choose] = useState("");
  const [threshold, setThreshold] = useState("100");
  const [cron, setCron] = useState("");
  const [consent, confirm] = useState(false);
  const [publish, setPublish] = useState<Version>();
  const [_revision, refresh] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, warn] = useState(false);
  const [offline, failed] = useState(false);
  // biome-ignore lint/correctness/useExhaustiveDependencies: refresh restarts polling and invalidates pending responses
  useEffect(() => {
    let live = true;
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        const [items, history] = await Promise.all([
          request<Shared[]>(`${root}/suites`),
          request<Job[]>(`${root}/jobs`),
        ]);
        if (live) {
          list(items);
          load(history);
          failed(false);
        }
      } catch {
        if (live) failed(true);
      } finally {
        if (live) timer = setTimeout(poll, 10000);
      }
    }
    void poll();
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [_revision]);
  useEffect(() => {
    let live = true;
    if (selected)
      void request<Suite>(`${root}/suites/${selected}`)
        .then((data) => {
          if (live) show(data);
        })
        .catch(() => {
          if (live) warn(true);
        });
    return () => {
      live = false;
    };
  }, [selected]);
  function change(id: string) {
    select(id);
    show(undefined);
    confirm(false);
    warn(false);
  }
  async function post(path: string, body?: unknown) {
    if (busy) return;
    setBusy(true);
    warn(false);
    confirm(false);
    try {
      const created = await request<{id: string}>(root + path, {method: "POST", body: JSON.stringify(body)});
      if (path === "/suites") change(created.id);
      refresh((n) => n + 1);
    } catch {
      warn(true);
    } finally {
      setBusy(false);
      setPublish(undefined);
    }
  }
  const labels: Record<string, string> = {
    scheduled: t("定时计划"),
    queued: t("排队中"),
    running: t("正在执行"),
    passed: t("质量门禁通过"),
    failed: t("质量门禁未通过"),
    cancelled: t("已取消"),
  };
  const ready = !!preview && agents.some((a) => a.id === target) && /^(100|[1-9]\d?)$/.test(threshold);
  return (
    <Card
      size="small"
      title={t("租户评测与后台队列")}
      extra={
        <Button size="small" onClick={() => refresh((n) => n + 1)}>
          {t("刷新")}
        </Button>
      }
    >
      <div className="eval-stack">
        {version && (
          <div className="eval-actions">
            <Button disabled={busy} onClick={() => setPublish(version)}>
              {t("发布当前本机版本")}
            </Button>
            <small>
              {version.suite.name} · {version.id.slice(0, 8)}
            </small>
          </div>
        )}
        {publish && (
          <Modal
            open
            title={t("确认发布到当前租户？")}
            okText={t("发布共享版本")}
            cancelText={t("取消")}
            confirmLoading={busy}
            onCancel={() => setPublish(undefined)}
            onOk={() => void post("/suites", publish.suite)}
          >
            <p>{t("具备 Agent 写权限的租户成员可以查看全部输入与断言。请先核对敏感信息。")}</p>
            <pre style={{maxHeight: 300, overflow: "auto", whiteSpace: "pre-wrap"}}>
              {JSON.stringify(publish.suite, null, 2)}
            </pre>
          </Modal>
        )}
        {offline && <small role="alert">{t("暂时无法刷新后台队列，显示的数据可能已过期。")}</small>}
        {error && <small role="alert">{t("请求失败，请检查权限、密钥状态和定时配置。")}</small>}
        {suites.length > 0 && (
          <Select
            aria-label={t("共享套件")}
            placeholder={t("共享套件")}
            disabled={busy}
            value={selected || undefined}
            options={suites.map((s) => ({
              value: s.id,
              label: `${s.name} · ${s.id.slice(0, 8)} (${s.count})`,
            }))}
            onChange={(id) => change(String(id))}
          />
        )}
        {preview && (
          <>
            <Disclosure>
              <DisclosureSummary>{t("核对输入与断言")}</DisclosureSummary>
              <pre>{JSON.stringify(preview, null, 2)}</pre>
            </Disclosure>
            <div className="eval-actions">
              <Button
                onClick={() =>
                  downloadText(JSON.stringify(preview, null, 2), "shared-suite.json", "application/json")
                }
              >
                {t("下载评测套件")}
              </Button>
              <Select
                style={{minWidth: 190}}
                aria-label={t("后台目标 Agent")}
                placeholder={t("后台目标 Agent")}
                disabled={busy}
                value={target || undefined}
                options={agents.map((a) => ({value: a.id, label: a.name}))}
                onChange={(id) => {
                  choose(String(id));
                  confirm(false);
                }}
              />
              <span>{t("最低通过率 (%)")}</span>
              <Input
                style={{width: 80}}
                aria-label={t("后台最低通过率")}
                value={threshold}
                disabled={busy}
                onChange={(e) => {
                  setThreshold(e.target.value);
                  confirm(false);
                }}
              />
            </div>
            <Input
              aria-label={t("定时回归表达式")}
              placeholder={t("留空立即排队，或输入 UTC 五段 cron，如 0 2 * * 1")}
              disabled={busy}
              value={cron}
              onChange={(e) => {
                setCron(e.target.value);
                confirm(false);
              }}
            />
            <Checkbox disabled={busy || !ready} checked={consent} onChange={(e) => confirm(e.target.checked)}>
              {t("确认后台创建 Ask 会话并调用模型。定时计划会持续产生用量，直到取消。")}
            </Checkbox>
            <Button
              type="primary"
              disabled={!ready || !consent || busy || offline}
              onClick={() =>
                void post("/jobs", {
                  suite_id: selected,
                  agent_id: target,
                  threshold: Number(threshold),
                  ...(cron.trim() ? {schedule: cron.trim()} : {}),
                })
              }
            >
              {cron.trim() ? t("创建定时回归") : t("加入后台队列")}
            </Button>
          </>
        )}
        {preview && target && (
          <EvaluationTrends
            key={JSON.stringify([selected, target])}
            jobs={jobs}
            suite={selected}
            agent={target}
            preview={preview}
            onDraft={onDraft}
          />
        )}
        {preview && target && (
          <EvaluationAlerts
            key={JSON.stringify(["alerts", selected, target])}
            suite={selected}
            agent={target}
          />
        )}
        <strong>{t("定时计划与最近 30 个批次")}</strong>
        {jobs.map((job) => (
          <Disclosure key={job.id}>
            <DisclosureSummary>
              <Tag color={job.gate ? "green" : job.status === "failed" ? "red" : "blue"}>
                {labels[job.status] ?? job.status}
              </Tag>{" "}
              {suites.find((s) => s.id === job.suite_id)?.name ?? job.suite_id} ·{" "}
              {agents.find((a) => a.id === job.agent_id)?.name ?? job.agent_id} ·{" "}
              {new Date(job.created_at).toLocaleString(language)}
            </DisclosureSummary>
            <div className="eval-stack">
              <code>{job.id}</code>
              {job.next_at ? (
                <small>
                  {t(
                    "下次执行 {0} · {1} UTC",
                    new Date(job.next_at).toLocaleString(language),
                    job.schedule ?? "",
                  )}
                </small>
              ) : (
                <small>
                  {t(
                    "通过 {0} / {1} · 门槛 {2}%",
                    job.results.filter((r) => !r.failures.length).length,
                    suites.find((s) => s.id === job.suite_id)?.count ?? "—",
                    job.threshold,
                  )}
                </small>
              )}
              {job.results.map((r) => (
                <div key={r.name}>
                  {r.name} · {r.failures.join(", ") || t("断言通过")} · {r.ms ?? "—"} ms
                </div>
              ))}
              <div className="eval-actions">
                {!job.schedule && (
                  <Button
                    onClick={() =>
                      downloadText(JSON.stringify(job, null, 2), "batch.json", "application/json")
                    }
                  >
                    {t("下载批次报告")}
                  </Button>
                )}
                {job.can_cancel && ["queued", "running", "scheduled"].includes(job.status) && (
                  <Button disabled={busy} onClick={() => void post(`/jobs/${job.id}/cancel`)}>
                    {job.schedule ? t("取消定时计划") : t("停止后续用例")}
                  </Button>
                )}
              </div>
            </div>
          </Disclosure>
        ))}
      </div>
    </Card>
  );
}
