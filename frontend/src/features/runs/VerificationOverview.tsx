import {Button, Spin, Tag} from "@prism/ui";
import {useCallback, useEffect, useState} from "react";
import {api} from "../../api";
import {usePreferences} from "../../preferences/Preferences";
import type {RunEvent} from "../../types";

export function VerificationOverview({onError}: {onError: (error: unknown) => void}) {
  const {t} = usePreferences();
  const [events, setEvents] = useState<RunEvent[]>();
  const [busy, setBusy] = useState(false);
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
  const count = (key: string) => events?.filter((e) => e.payload.outcome === key).length ?? 0;
  return (
    <section className="run-filters">
      {events ? (
        <>
          <span>
            {t("最近可见核验")} · {events.length}
          </span>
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
          <Button size="small" disabled={busy} onClick={() => void load()}>
            {t("刷新")}
          </Button>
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
