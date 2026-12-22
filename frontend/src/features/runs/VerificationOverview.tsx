import {Button, Tag} from "@prism/ui";
import {useState} from "react";
import {api} from "../../api";
import {usePreferences} from "../../preferences/Preferences";
import type {RunEvent} from "../../types";

export function VerificationOverview({onError}: {onError: (error: unknown) => void}) {
  const {language} = usePreferences();
  const en = language === "en";
  const [events, setEvents] = useState<RunEvent[]>();
  const [busy, setBusy] = useState(false);
  async function load() {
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
  }
  const count = (key: string) => events?.filter((e) => e.payload.outcome === key).length ?? 0;
  return (
    <section className="run-filters">
      <Button size="small" disabled={busy} onClick={() => void load()}>
        {en ? "Verification overview" : "核验概览"}
      </Button>
      {events && (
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
        </>
      )}
    </section>
  );
}
