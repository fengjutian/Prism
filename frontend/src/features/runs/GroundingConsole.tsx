import {Button, Card, Input, Select, Tag} from "@prism/ui";
import {useEffect, useState} from "react";
import {request} from "../../client/transport";
import {usePreferences} from "../../preferences/Preferences";
import {useAuth} from "../../stores/auth";
import {time} from "../../shared/format";
import type {Agent} from "../../types";

type Incident = {
  run_id: string;
  created_at: string;
  status: string;
  owner: string;
  note: string;
  outcome: string;
  revision: number;
};
type Report = {
  version_id: string;
  date: string;
  metrics: Record<string, number | null>;
  failed: string[];
  counts: Record<string, number>;
};
type Props = {agents: Agent[]; onError: (e: unknown) => void};
const names: Record<string, string> = {
  hallucination_rate: "幻觉率",
  faithfulness: "忠实度",
  citation_precision: "引用精确率",
  citation_recall: "引用召回率",
  tool_grounding: "工具一致率",
  numerical_accuracy: "数字准确率",
  abstention_accuracy: "应拒答命中率",
  false_refusal_rate: "误拒率",
  verification_coverage: "核验覆盖率",
  task_completion: "任务完成率",
};
const states: Record<string, string> = {
  open: "待处理",
  reviewing: "复核中",
  resolved: "已解决",
  dismissed: "误报",
};

function Triage({item, onError, reload}: {item: Incident; reload: () => void; onError: Props["onError"]}) {
  const en = usePreferences().language === "en";
  const [note, setNote] = useState("");
  const [saving, setSaving] = useState(false);
  async function change(status: string) {
    setSaving(true);
    try {
      await request(`/grounding/incidents/${encodeURIComponent(item.run_id)}`, {
        method: "POST",
        body: JSON.stringify({revision: item.revision, status, note: note.trim()}),
      });
      reload();
    } catch (e) {
      onError(e);
    } finally {
      setSaving(false);
    }
  }
  const actions =
    item.status === "open"
      ? ["reviewing"]
      : item.status === "reviewing"
        ? ["resolved", "dismissed", "open"]
        : ["open"];
  const labels: Record<string, string> = en
    ? {reviewing: "Claim", resolved: "Resolve", dismissed: "False positive", open: "Reopen"}
    : {reviewing: "认领", resolved: "确认解决", dismissed: "标为误报", open: "重新打开"};
  return (
    <article>
      <p>
        <Tag>{item.outcome}</Tag> <code>{item.run_id}</code> · {time(item.created_at, en ? "en" : "zh-CN")}{" "}
        {item.owner}
      </p>
      {item.note && <p>{item.note}</p>}
      <div className="run-filters">
        <Input
          aria-label={en ? "Review note" : "处置说明"}
          placeholder={en ? "Reason or corrective action" : "填写复核依据或整改内容"}
          value={note}
          maxLength={1000}
          onChange={(e) => setNote(e.target.value)}
        />
        {actions.map((status) => (
          <Button
            key={status}
            size="small"
            disabled={saving || !note.trim()}
            onClick={() => void change(status)}
          >
            {labels[status]}
          </Button>
        ))}
      </div>
    </article>
  );
}

export function GroundingConsole({agents, onError}: Props) {
  const en = usePreferences().language === "en";
  const admin = useAuth((s) => s.me?.permissions.includes("write:policy"));
  const [mode, setMode] = useState("");
  const [filter, setFilter] = useState("");
  const [page, setPage] = useState(0);
  const [reload, setReload] = useState(0);
  const [rows, setRows] = useState<(Incident | Report)[]>();
  const [metric, setMetric] = useState("hallucination_rate");
  const triage = mode === "incidents";
  function select(value: string) {
    setFilter(value);
    setPage(0);
    setRows(undefined);
  }
  function toggle(next: string) {
    setMode(mode === next ? "" : next);
    select(next === "incidents" ? "open" : (agents[0]?.id ?? ""));
  }
  // biome-ignore lint/correctness/useExhaustiveDependencies: reload refreshes the queue after a transition.
  useEffect(() => {
    if (!mode || !filter || (triage && !admin)) return;
    let active = true;
    setRows(undefined);
    const query = triage ? `incidents?status=${filter}&` : `quality/${encodeURIComponent(filter)}?`;
    request<(Incident | Report)[]>(`/grounding/${query}offset=${page * 50}`)
      .then((items) => {
        if (active) setRows(items);
      })
      .catch((err) => {
        if (active) {
          onError(err);
          setMode("");
        }
      });
    return () => {
      active = false;
    };
  }, [mode, filter, page, reload, admin, triage, onError]);
  const reports = triage ? [] : ((rows ?? []) as Report[]);
  const label = (k: string) => (en ? k.replaceAll("_", " ") : (names[k] ?? k));
  return (
    <>
      <div className="run-filters">
        {admin && (
          <Button size="small" onClick={() => toggle("incidents")}>
            {en ? "Review incidents" : "幻觉事故处置"}
          </Button>
        )}
        {!!agents.length && (
          <Button size="small" onClick={() => toggle("quality")}>
            {en ? "Quality trends" : "质量趋势"}
          </Button>
        )}
      </div>
      {mode && (!triage || admin) && (
        <Card
          size="small"
          className="run-review-card"
          title={triage ? (en ? "Review queue" : "人工复核队列") : en ? "Version history" : "版本质量历史"}
        >
          <div className="run-filters">
            <Select
              aria-label={triage ? "Status" : "Agent"}
              value={filter}
              onChange={(v) => select(String(v))}
              options={
                triage
                  ? Object.entries(states).map(([value, text]) => ({value, label: en ? value : text}))
                  : agents.map((a) => ({value: a.id, label: a.name}))
              }
            />
            {!triage && (
              <Select
                aria-label={en ? "Metric" : "质量指标"}
                value={metric}
                onChange={(v) => setMetric(String(v))}
                options={Object.keys(names).map((value) => ({value, label: label(value)}))}
              />
            )}
            <Button size="small" disabled={!page} onClick={() => setPage(page - 1)}>
              {en ? "Previous" : "上一页"}
            </Button>
            <Button size="small" disabled={rows?.length !== 50} onClick={() => setPage(page + 1)}>
              {en ? "Next" : "下一页"}
            </Button>
            {!rows ? (
              <span className="muted">{en ? "Loading…" : "加载中…"}</span>
            ) : !rows.length ? (
              <span className="muted">{en ? "No records" : "暂无记录"}</span>
            ) : null}
          </div>
          {triage &&
            (rows as Incident[] | undefined)?.map((item) => (
              <Triage
                key={item.run_id + item.revision}
                item={item}
                onError={onError}
                reload={() => setReload((n) => n + 1)}
              />
            ))}
          {reports.map((report) => {
            const value = report.metrics[metric];
            return (
              <section key={report.date + report.version_id}>
                <div className="run-filters">
                  <span>{time(report.date, en ? "en" : "zh-CN")}</span>
                  <code>{report.version_id.slice(0, 12)}</code>
                  <strong>{value == null ? "—" : `${(value * 100).toFixed(2)}%`}</strong>
                  <Tag>{report.failed.length ? (en ? "Blocked" : "未通过") : en ? "Passed" : "通过"}</Tag>
                </div>
                <div style={{height: 6, background: "rgba(127,127,127,.14)"}}>
                  <div
                    style={{
                      height: 6,
                      width: `${(value ?? 0) * 100}%`,
                      background: report.failed.includes(metric) ? "#d97706" : "#0d9488",
                    }}
                  />
                </div>
                <p>
                  {en ? "Claims" : "声明数"} {report.counts.claims} · {en ? "Tasks" : "任务数"}{" "}
                  {report.counts.tasks} {report.failed.map(label).join(" / ")}
                </p>
              </section>
            );
          })}
        </Card>
      )}
    </>
  );
}
