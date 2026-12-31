import {Card, Table, Tag, Upload} from "@prism/ui";
import {useState} from "react";
import {usePreferences} from "../../../preferences/Preferences";
import {reportCases, reportDiff} from "./reportDiff";

type Loaded = {name: string; data: ReturnType<typeof reportCases>};
export function ReportComparison() {
  const {t} = usePreferences();
  const [files, setFiles] = useState<(Loaded | null | undefined)[]>([]);
  const [busy, setBusy] = useState(false);
  async function read(file: File, i: number) {
    setBusy(true);
    let item: Loaded | null = null;
    try {
      if (file.size <= 8_000_000) item = {name: file.name, data: reportCases(await file.text())};
    } catch {
      item = null;
    }
    setFiles((old) => {
      const next = [...old];
      next[i] = item;
      return next;
    });
    setBusy(false);
  }
  const report = files[0] && files[1] ? reportDiff(files[0].data, files[1].data) : null;
  const labels: Record<string, string> = {
    regressed: t("退化"),
    fixed: t("修复"),
    same: t("未变化"),
    removed: t("缺失"),
    added: t("新增"),
  };
  const status = (r?: {passed: boolean}) => (!r ? "—" : r.passed ? t("通过") : t("失败"));
  return (
    <Card title={t("版本对比 · CI 报告")}>
      <div className="eval-stack">
        <small>{t("选择两份 evaluation.json，仅在浏览器中按套件和用例名对比。")}</small>
        <div className="eval-actions">
          {[t("导入基线报告"), t("导入候选报告")].map((label, i) => (
            <div key={label}>
              <Upload
                disabled={busy}
                accept=".json"
                showUploadList={false}
                beforeUpload={(file) => {
                  void read(file as File, i);
                  return false;
                }}
              >
                <span>{label}</span>
              </Upload>
              {files[i]?.name}
              {files[i] === null && <small role="alert">{t("报告不完整、格式无效或超过 8 MB。")}</small>}
            </div>
          ))}
        </div>
        {report && (
          <>
            <div className="eval-actions">
              <Tag>{report.gate ? t("门禁通过") : t("门禁未通过")}</Tag>
              {Object.entries(labels).map(([key, label]) => (
                <strong key={key}>
                  {label} {report.rows.filter((r) => r.change === key).length}
                </strong>
              ))}
            </div>
            {files.map((file, i) => {
              if (!file) return null;
              const passed = Array.from(file.data.values()).filter((row) => row.passed).length;
              const rate = (100 * passed) / file.data.size;
              return (
                <div key={i === 0 ? "baseline" : "candidate"}>
                  <strong>
                    {i === 0 ? t("基线") : t("候选")} · {t("通过 {0} / {1}", passed, file.data.size)} ·{" "}
                    {rate.toFixed(1)}%
                  </strong>
                  <div
                    style={{
                      height: 9,
                      borderRadius: 5,
                      overflow: "hidden",
                      background: "rgba(128,128,128,.2)",
                    }}
                  >
                    <div
                      style={{height: "100%", background: i === 0 ? "#6684b0" : "#159776", width: rate + "%"}}
                    />
                  </div>
                </div>
              );
            })}
            {[report.latency, report.cost].map((m, i) => (
              <div key={i === 0 ? "ms" : "usd"}>
                {i === 0 ? t("P95 延迟（毫秒）") : t("总费用（美元）")} · {m.left} → {m.right} ·{" "}
                {t("配对样本 {0}", m.count)}
              </div>
            ))}
            <Table
              size="small"
              rowKey="key"
              scroll={{x: 550}}
              dataSource={report.rows}
              columns={[
                {
                  title: t("套件 / 用例"),
                  render: (_, r) => (
                    <span>
                      {(r.left ?? r.right)?.suite} / {(r.left ?? r.right)?.name}
                    </span>
                  ),
                },
                {title: t("基线"), render: (_, r) => status(r.left)},
                {title: t("候选"), render: (_, r) => status(r.right)},
                {title: t("变化"), render: (_, r) => <Tag>{labels[r.change]}</Tag>},
                {
                  title: t("延迟变化（毫秒）"),
                  render: (_, r) =>
                    r.left?.latency_ms != null && r.right?.latency_ms != null
                      ? (r.right.latency_ms - r.left.latency_ms).toFixed(1)
                      : "—",
                },
              ]}
            />
          </>
        )}
      </div>
    </Card>
  );
}
