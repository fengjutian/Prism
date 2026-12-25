import {Button, Spin, Tag} from "@prism/ui";
import {useCallback, useEffect, useState} from "react";
import {api} from "../../api";
import {usePreferences} from "../../preferences/Preferences";
import type {RunEvent} from "../../types";

export function VerificationOverview({onError}: {onError: (error: unknown) => void}) {
  const {language} = usePreferences();
  const en = language === "en";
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
            {en ? "Latest visible checks" : "最近可见核验"} · {events.length}
          </span>
          <Tag>
            {en ? "Verified" : "直接通过"} {count("verified")}
          </Tag>
          <Tag>
            {en ? "Corrected" : "纠正后通过"} {count("corrected")}
          </Tag>
          <Tag>
            {en ? "Insufficient evidence" : "证据不足"} {count("missing_evidence")}
          </Tag>
          <Tag>
            {en ? "Rejected" : "未通过"} {count("rejected")}
          </Tag>
          <Tag>
            {en ? "Unavailable" : "核验异常"} {count("unavailable")}
          </Tag>
          <Button size="small" disabled={busy} onClick={() => void load()}>
            {en ? "Refresh" : "刷新"}
          </Button>
        </>
      ) : busy ? (
        <span role="status" className="muted">
          <Spin size="small" /> {en ? "Loading…" : "加载中…"}
        </span>
      ) : (
        <span className="muted">{en ? "Verification overview unavailable" : "核验概览暂不可用"}</span>
      )}
    </section>
  );
}
