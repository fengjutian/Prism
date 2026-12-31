import {
  Button,
  Card,
  Checkbox,
  Disclosure,
  DisclosureSummary,
  downloadText,
  Input,
  Modal,
  Progress,
  Select,
  Table,
  Tabs,
  type TableColumnsType,
  Tag,
  Upload,
} from "@prism/ui";
import {useEffect, useRef, useState} from "react";
import {usePreferences} from "../../../preferences/Preferences";
import {useAuth} from "../../../stores/auth";
import {useWorkspace} from "../../../stores/workspace";
import {
  compareReports,
  evaluateCase,
  gate,
  parseSuite,
  readLibrary,
  type Report,
  saveVersion,
  updateLibrary,
} from "./evalLibrary";
import "./evaluations.css";
import {SharedEvaluations} from "./SharedEvaluations";
import {EvaluationAgents} from "./EvaluationAgents";
import {ReportComparison} from "./ReportComparison";

export default function EvaluationsPage() {
  const me = useAuth((s) => s.me);
  const {t} = usePreferences();
  if (!me?.key_id || me.impersonator || !me.permissions.includes("read"))
    return <p>{t("请使用本人账号查看本机评测数据。")}</p>;
  return <Library key={me.key_id} owner={me.key_id} writable={me.permissions.includes("write:agents")} />;
}

function Library({owner, writable}: {owner: string; writable: boolean}) {
  const {t, language} = usePreferences();
  const [tab, setTab] = useState("local");
  const agents = useWorkspace((s) => s.agents);
  const [library, setLibrary] = useState(() => {
    try {
      return readLibrary(owner);
    } catch {
      return null;
    }
  });
  const [selected, select] = useState("");
  const [deleting, setDeleting] = useState(false);
  const [raw, edit] = useState("");
  const editor = useRef<HTMLDivElement>(null);
  const [target, setTarget] = useState("");
  const [threshold, setThreshold] = useState("100");
  const [confirmed, confirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const [stopping, setStopping] = useState(false);
  const [live, track] = useState<Report>();
  const [error, warn] = useState(false);
  const [fileError, invalid] = useState(false);
  const mounted = useRef(true);
  const stop = useRef(false);
  const running = useRef(false);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      stop.current = true;
    };
  }, []);
  if (!library) return <p role="alert">{t("本机评测数据不可读，请检查浏览器存储。")}</p>;
  const {versions, reports} = library;
  const version = versions.find((v) => v.id === selected) ?? versions[0];
  const agent = agents.find((a) => a.id === target);
  const validThreshold = /^(100|[1-9]\d?)$/.test(threshold);
  const parsed = parseSuite(raw);
  const example = JSON.stringify(
    {
      name: "regression",
      cases: [
        {
          name: "sum",
          prompt: "2 + 2 = ?",
          expect: {run_status: "succeeded", contains: ["4"], max_tool_calls: 0},
        },
      ],
    },
    null,
    2,
  );
  function save() {
    try {
      const data = saveVersion(owner, raw);
      setLibrary(data);
      select(data.versions[0].id);
      edit("");
      confirm(false);
      warn(false);
    } catch {
      warn(true);
    }
  }
  function remove(id: string) {
    try {
      setLibrary(
        updateLibrary(owner, (d) => ({
          versions: d.versions.filter((v) => v.id !== id),
          reports: d.reports.filter((r) => r.version !== id),
        })),
      );
      confirm(false);
      track(undefined);
      warn(false);
    } catch {
      warn(true);
    }
  }
  async function execute() {
    if (running.current || !version || !agent || !confirmed || !validThreshold || !writable) return;
    running.current = true;
    stop.current = false;
    setStopping(false);
    setBusy(true);
    confirm(false);
    warn(false);
    let report: Report = {
      id: crypto.randomUUID(),
      suite: version.suite.name,
      version: version.id,
      created: new Date().toISOString(),
      agent: agent.name,
      total: version.suite.cases.length,
      threshold: Number(threshold),
      results: [],
    };
    track(report);
    const active = () =>
      mounted.current && useAuth.getState().me?.key_id === owner && !useAuth.getState().me?.impersonator;
    try {
      for (const item of version.suite.cases) {
        if (!active() || stop.current) break;
        const outcome = await evaluateCase(agent.id, item, active);
        if (!active()) return;
        report = {...report, results: [...report.results, outcome]};
        track(report);
        setLibrary(
          updateLibrary(owner, (d) => {
            if (!d.versions.some((v) => v.id === version.id)) throw new Error("missing suite");
            return {...d, reports: [report, ...d.reports.filter((r) => r.id !== report.id)].slice(0, 30)};
          }),
        );
      }
    } catch {
      if (mounted.current) warn(true);
    } finally {
      running.current = false;
      if (mounted.current) setBusy(false);
    }
  }
  const local = (
    <>
      <Card size="small" title={t("评测集版本 · {0}", versions.length)}>
        <div className="eval-stack">
          <small>{t("本机版本未加密。只有主动发布的套件会共享给当前租户的评测成员。")}</small>
          {version && (
            <Select
              aria-label={t("评测集版本")}
              value={version.id}
              disabled={busy}
              onChange={(id) => {
                select(String(id));
                confirm(false);
                track(undefined);
              }}
              options={versions.map((v) => ({
                value: v.id,
                label: `${v.suite.name} · ${new Date(v.created).toLocaleString(language)} · ${v.id.slice(0, 8)}`,
              }))}
            />
          )}
          <div className="eval-actions">
            <Button
              disabled={busy}
              onClick={() => {
                edit(example);
                invalid(false);
              }}
            >
              {t("使用示例新建")}
            </Button>
            <Upload
              accept=".json,application/json"
              showUploadList={false}
              disabled={busy}
              beforeUpload={(file) => {
                if (file.size > 2000000) {
                  invalid(true);
                  edit("");
                  return false;
                }
                void (file as File)
                  .text()
                  .then((value) => {
                    edit(value);
                    invalid(false);
                  })
                  .catch(() => {
                    invalid(true);
                    edit("");
                  });
                return false;
              }}
            >
              <span>{t("导入套件 JSON")}</span>
            </Upload>
            {version && (
              <>
                <Button
                  disabled={busy}
                  onClick={() => {
                    edit(JSON.stringify(version.suite, null, 2));
                    invalid(false);
                  }}
                >
                  {t("编辑为新版本")}
                </Button>
                <Button
                  onClick={() =>
                    downloadText(JSON.stringify(version.suite, null, 2), "suite.json", "application/json")
                  }
                >
                  {t("下载评测套件")}
                </Button>
                <Button disabled={busy} onClick={() => setDeleting(true)}>
                  {t("删除此版本")}
                </Button>
                <Modal
                  open={deleting}
                  title={t("删除此版本和关联的本机报告？")}
                  okText={t("删除此版本")}
                  cancelText={t("取消")}
                  onCancel={() => setDeleting(false)}
                  onOk={() => {
                    setDeleting(false);
                    remove(version.id);
                  }}
                >
                  {version.suite.name} · {version.id.slice(0, 8)}
                </Modal>
              </>
            )}
          </div>
          {fileError && <small role="alert">{t("无法读取文件，请选择小于 2 MB 的 JSON。")}</small>}
          {raw !== "" && (
            <div className="eval-stack" ref={editor}>
              <Input.TextArea
                rows={10}
                aria-label={t("套件 JSON")}
                value={raw}
                onChange={(e) => edit(e.target.value)}
              />
              {!parsed && (
                <small role="alert">
                  {t("请检查套件格式。仅支持 1 至 50 个不同名的文本用例，不接受工具授权或模拟回复。")}
                </small>
              )}
              <div className="eval-actions">
                <Button type="primary" disabled={!parsed || busy} onClick={save}>
                  {t("保存为新版本")}
                </Button>
                <Button onClick={() => edit("")}>{t("取消编辑")}</Button>
              </div>
            </div>
          )}
          <small>{t("支持成功状态、包含与排除文本、工具次数和耗时上限。其他套件请使用命令行执行器。")}</small>
        </div>
      </Card>
      {version && (
        <Card size="small" title={t("批量评测 · {0} 个用例", version.suite.cases.length)}>
          <div className="eval-stack">
            <Disclosure>
              <DisclosureSummary>{t("核对输入与断言")}</DisclosureSummary>
              <pre>{JSON.stringify(version.suite, null, 2)}</pre>
            </Disclosure>
            <div className="eval-actions">
              <Select
                style={{minWidth: 200}}
                aria-label={t("评测目标 Agent")}
                placeholder={t("评测目标 Agent")}
                disabled={busy}
                value={target || undefined}
                options={agents.map((a) => ({value: a.id, label: `${a.name} · ${a.model}`}))}
                onChange={(v) => {
                  setTarget(String(v));
                  confirm(false);
                }}
              />
              <span>{t("最低通过率 (%)")}</span>
              <Input
                style={{width: 85}}
                disabled={busy}
                aria-label={t("最低通过率 (%)")}
                value={threshold}
                onChange={(e) => {
                  setThreshold(e.target.value);
                  confirm(false);
                }}
              />
            </div>
            {!validThreshold && <small role="alert">{t("通过率须为 1 至 100 的整数。")}</small>}
            {writable ? (
              <Checkbox
                disabled={busy || !agent}
                checked={confirmed}
                onChange={(e) => confirm(e.target.checked)}
              >
                {t(
                  "已核对用例。同意每条新建并保留 Ask 会话，使用目标 Agent 的模型和只读工具，可能产生费用。",
                )}
              </Checkbox>
            ) : (
              <small>{t("当前账号没有创建评测会话的权限。")}</small>
            )}
            <div className="eval-actions">
              {busy ? (
                <Button
                  disabled={stopping}
                  onClick={() => {
                    stop.current = true;
                    setStopping(true);
                  }}
                >
                  {stopping ? t("等待当前用例结束") : t("停止后续用例")}
                </Button>
              ) : (
                <Button
                  type="primary"
                  disabled={!confirmed || !validThreshold || !agent || !!raw || !writable}
                  onClick={() => void execute()}
                >
                  {t("开始批量评测")}
                </Button>
              )}
              {live && (
                <span role="status">
                  {t("已执行 {0} / {1}，通过 {2}", live.results.length, live.total, gate(live).passed)}
                </span>
              )}
            </div>
            {live && <Progress percent={(100 * live.results.length) / live.total} showInfo={false} />}
          </div>
        </Card>
      )}
    </>
  );
  const queue = (
    <SharedEvaluations
      version={version}
      onDraft={
        raw || busy
          ? undefined
          : (json) => {
              setTab("local");
              edit(json);
              invalid(false);
              confirm(false);
              requestAnimationFrame(() => editor.current?.scrollIntoView({block: "center"}));
            }
      }
    />
  );
  return (
    <div className="workspace-page eval-page">
      <Tabs
        className="workspace-tabs"
        lazy
        activeKey={tab === "queue" && !writable ? "local" : tab}
        onChange={setTab}
        items={[
          {key: "local", label: t("本机评测"), children: local},
          ...(writable ? [{key: "queue", label: t("后台队列"), children: queue}] : []),
          {key: "agents", label: t("评测 Agent"), children: <EvaluationAgents writable={writable} />},
          {key: "comparison", label: t("CI 报告对比"), children: <ReportComparison />},
          {
            key: "history",
            label: t("历史报告"),
            children: <History key={reports[0]?.id} reports={reports} />,
          },
        ]}
      />
      {error && <p role="alert">{t("本机评测数据保存失败，请检查存储空间。")}</p>}
    </div>
  );
}

function History({reports}: {reports: Report[]}) {
  const {t, language} = usePreferences();
  const [id, choose] = useState("");
  const [base, compare] = useState("");
  const report = reports.find((r) => r.id === id) ?? reports[0];
  const previous = reports.find((r) => r.id === base);
  if (!report)
    return (
      <div className="workspace-tabs-pane">
        <small>{t("暂无评测报告。")}</small>
      </div>
    );
  const summary = gate(report);
  const options = reports.map((r) => ({
    value: r.id,
    label: `${r.suite} · ${r.version.slice(0, 8)} · ${r.agent} · ${new Date(r.created).toLocaleString(language)}`,
  }));
  const changes = {
    added: t("新增用例"),
    removed: t("移除用例"),
    better: t("由失败转为通过"),
    worse: t("由通过转为失败"),
    same: t("结果不变"),
  };
  const rows = previous ? compareReports(previous, report) : [];
  const columns: TableColumnsType<(typeof rows)[number]> = [
    {title: t("用例名称"), dataIndex: "name"},
    {title: t("结果变化"), dataIndex: "change", render: (_, r) => changes[r.change]},
    {title: t("耗时差值 (ms)"), dataIndex: "delta", render: (_, r) => r.delta ?? "—"},
  ];
  return (
    <Card size="small" title={t("历史报告与版本对比")}>
      <div className="eval-stack">
        <Select
          aria-label={t("当前报告")}
          options={options}
          value={report.id}
          onChange={(v) => {
            choose(String(v));
            compare("");
          }}
        />
        <div className="eval-actions">
          <Tag color={summary.ok ? "green" : "orange"}>
            {summary.ok ? t("质量门禁通过") : summary.complete ? t("质量门禁未通过") : t("批次未完成")}
          </Tag>
          <strong>{t("通过 {0} / {1} · 门槛 {2}%", summary.passed, report.total, report.threshold)}</strong>
          <Button
            onClick={() => downloadText(JSON.stringify(report, null, 2), "report.json", "application/json")}
          >
            {t("下载批次报告")}
          </Button>
        </div>
        {report.results.map((r) => (
          <div key={r.name} className="eval-actions">
            <strong>{r.name}</strong>
            <Tag color={r.failures.length ? "red" : "green"}>
              {r.failures.length ? r.failures.join(", ") : t("断言通过")}
            </Tag>
            <small>
              {r.ms} ms · {r.runId ?? "—"}
            </small>
          </div>
        ))}
        {summary.complete && reports.length > 1 && (
          <Select
            allowClear
            aria-label={t("基准报告")}
            placeholder={t("选择已完成的报告，按用例名对比")}
            value={base || undefined}
            options={options.filter((o, i) => o.value !== report.id && gate(reports[i]).complete)}
            onChange={(v) => compare(v ? String(v) : "")}
          />
        )}
        {previous && (
          <Table size="small" rowKey="name" columns={columns} dataSource={rows} aria-label={t("结果变化")} />
        )}
      </div>
    </Card>
  );
}
