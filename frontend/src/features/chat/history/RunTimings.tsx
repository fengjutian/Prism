import {Disclosure, DisclosureSummary, Spin} from "@prism/ui";
import {useEffect, useState} from "react";
import {api, request} from "../../../api";
import {usePreferences} from "../../../preferences/Preferences";

type Report = {
  run_id: string;
  duration_ms: number | null;
  tool_calls: number;
  repeated_reads: number;
  steps: {step: number; tool: string; duration_ms: number | null}[];
  repeat_groups: {path: string; start_line: number; end_line: number | null; count: number}[];
};
export function RunTimings({id}: {id: string}) {
  const {t} = usePreferences();
  const [open, setOpen] = useState(false);
  const [reports, setReports] = useState<Report[]>([]);
  const [status, setStatus] = useState("");
  const [loading, setLoading] = useState(false);
  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    setLoading(true);
    setStatus("");
    setReports([]);
    void (async () => {
      const runs = await api.runs({conversation_id: id, limit: 2});
      const items = await Promise.all(
        runs.items.map((run) => request<Report>(`/runs/${run.id}/timeline`, {signal: controller.signal})),
      );
      if (!controller.signal.aborted) {
        setReports(items);
        setStatus(items.length ? "" : "暂无运行记录");
        setLoading(false);
      }
    })().catch(() => {
      if (!controller.signal.aborted) {
        setStatus("读取运行记录失败");
        setLoading(false);
      }
    });
    return () => controller.abort();
  }, [open, id]);
  return (
    <Disclosure onToggle={(e) => setOpen(e.currentTarget.open)}>
      <DisclosureSummary>{t("最近两次运行耗时")}</DisclosureSummary>
      {loading ? (
        <p role="status">
          <Spin size="small" /> {t("加载中…")}
        </p>
      ) : (
        status && <p>{t(status)}</p>
      )}
      <div style={{display: "grid", gridTemplateColumns: "repeat(auto-fit,minmax(185px,1fr))", gap: 12}}>
        {reports.map((r, i) => (
          <section key={r.run_id}>
            <strong>{t(i ? "上一次运行" : "最近运行")}</strong>
            <p>
              {r.duration_ms == null ? "—" : `${r.duration_ms} ms`} · {t("工具调用")} {r.tool_calls} ·{" "}
              {t("重复读取")} {r.repeated_reads}
            </p>
            <ol>
              {r.steps
                .filter((s) => s.duration_ms != null)
                .sort((a, b) => (b.duration_ms ?? 0) - (a.duration_ms ?? 0))
                .slice(0, 5)
                .map((s) => (
                  <li key={s.step}>
                    {s.tool} · {s.duration_ms} ms
                  </li>
                ))}
            </ol>
            {r.repeat_groups.map((g) => (
              <p key={JSON.stringify(g)}>
                {g.path} [{g.start_line}–{g.end_line ?? "EOF"}] × {g.count}
              </p>
            ))}
          </section>
        ))}
      </div>
    </Disclosure>
  );
}
