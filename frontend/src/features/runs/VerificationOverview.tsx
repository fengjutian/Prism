import {Button, Select, Spin, Tag} from "@prism/ui";
import {useCallback, useEffect, useState} from "react";
import {api} from "../../api";
import {usePreferences} from "../../preferences/Preferences";
import type {RunEvent} from "../../types";

export function VerificationOverview({onError}: {onError: (error: unknown) => void}) {
  const {t} = usePreferences();
  const [events, setEvents] = useState<RunEvent[]>();
  const [busy, setBusy] = useState(false);
  const [risk, setRisk] = useState("all");
  const load = useCallback(async () => {
    setBusy(true);
    try {
      const page = await api.runLogs({runId: "", eventType: "knowledge.verification", limit: 100, offset: 0});
      setEvents(page.items.filter((e) => e.type === "knowledge.verification"));
    } catch (error) {
      setEvents(undefined);
      onError(error);
    } finally {
      setBusy(false);
    }
  }, [onError]);
  useEffect(() => {
    void load();
  }, [load]);
  const sample = events?.filter((e) => risk === "all" || e.payload.risk === risk) ?? [];
  const count = (key: string) => sample.filter((e) => e.payload.outcome === key).length;
  const rate = (n: number) => (sample.length ? `${((100 * n) / sample.length).toFixed(1)}%` : "—");
  const blocked = count("missing_evidence") + count("rejected") + count("unavailable") + count("stale");
  return (
    <section className="run-verification">
      {events ? (
        <>
          <div className="run-verification-toolbar">
            <span>
              {t("最近可见核验")} · {sample.length}/{events.length}
            </span>
            <Select
              aria-label={t("筛选核验风险等级")}
              value={risk}
              onChange={(v) => setRisk(String(v))}
              options={[
                {value: "all", label: t("全部风险等级")},
                ...["L0", "L1", "L2", "L3", "L4"].map((value) => ({value, label: value})),
              ]}
            />
            <Button size="small" disabled={busy} onClick={() => void load()}>
              {t("刷新")}
            </Button>
          </div>
          <div className="run-verification-rates">
            <strong>{t("核验拦截率 {0}", rate(blocked))}</strong>
            <strong>{t("纠正通过率 {0}", rate(count("corrected")))}</strong>
          </div>
          <div className="run-verification-metrics">
            <Tag>{t("双模型复核 {0}", sample.filter((e) => e.payload.cross_checked === true).length)}</Tag>
            <Tag>{t("出现分歧 {0}", sample.filter((e) => e.payload.disagreement === true).length)}</Tag>
            <Tag>{t("证据失效 {0}", count("stale"))}</Tag>
            <Tag>
              {t("直接通过")} {count("verified")}
            </Tag>
            <Tag>
              {t("纠正后通过")} {count("corrected")}
            </Tag>
            <Tag>
              {t("证据不足")} {count("missing_evidence")}
            </Tag>
            <Tag>
              {t("未通过")} {count("rejected")}
            </Tag>
            <Tag>
              {t("核验异常")} {count("unavailable")}
            </Tag>
          </div>
        </>
      ) : busy ? (
        <span role="status" className="muted">
          <Spin size="small" /> {t("加载中…")}
        </span>
      ) : (
        <span className="muted">{t("核验概览暂不可用")}</span>
      )}
    </section>
  );
}
