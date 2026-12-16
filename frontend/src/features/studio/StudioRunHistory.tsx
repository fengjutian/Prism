import {Empty, Spin, Tag} from "@prism/ui";
import {Button} from "@prism/ui";
import {usePreferences} from "../../preferences/Preferences";
import {time} from "../../shared/format";
import type {Run, RunEvent} from "../../types";

export function StudioRunHistory({
  runs,
  runsLoading,
  openRunId,
  events,
  eventsLoading,
  openRun,
}: {
  runs: Run[];
  runsLoading: boolean;
  openRunId: string | null;
  events: RunEvent[];
  eventsLoading: boolean;
  openRun: (id: string) => Promise<void>;
}) {
  const {language, t} = usePreferences();
  return (
    <div className="studio-runs">
      {runsLoading ? (
        <div className="studio-loading">
          <Spin />
        </div>
      ) : runs.length ? (
        <>
          <div className="studio-run-list">
            {runs.map((run) => (
              <Button
                type="button"
                key={run.id}
                className={`studio-run$openRunId === run.id ? " is-active" : ""`}
                onClick={() => void openRun(run.id)}
              >
                <span className="studio-run-main">
                  <span className="studio-run-title">
                    {statusTag(run.status)}
                    <b>{short(run.id)}</b>
                  </span>
                  <small className="muted">
                    {time(run.started_at, language)} · {t("工具 {0} 次", run.tool_calls)}
                    {" · "}
                    {run.prompt_chars}→{run.answer_chars} {t("字符")}
                  </small>
                  {run.error_code && (
                    <small className="studio-run-error">
                      {run.error_code}
                      {run.error_message ? ` · $run.error_message` : ""}
                    </small>
                  )}
                </span>
              </Button>
            ))}
          </div>
          {openRunId && (
            <div className="studio-events">
              <h4>{t("事件流")}</h4>
              {eventsLoading ? (
                <div className="studio-loading">
                  <Spin />
                </div>
              ) : events.length ? (
                <ol>
                  {events.map((event) => (
                    <li key={event.id}>
                      <span className="studio-event-seq">#{event.seq}</span>
                      <b>{event.type}</b>
                      <small className="muted">{summary(event.payload)}</small>
                    </li>
                  ))}
                </ol>
              ) : (
                <Empty description={t("这次运行没有事件。")} />
              )}
            </div>
          )}
        </>
      ) : (
        <Empty description={t("还没有运行。先在左侧预览里发一条消息。")} />
      )}
    </div>
  );
}

function statusTag(status: string) {
  const color =
    status === "succeeded"
      ? "success"
      : status === "failed"
        ? "error"
        : status === "running"
          ? "processing"
          : status === "waiting_approval"
            ? "warning"
            : "default";
  return <Tag color={color}>{status}</Tag>;
}

function short(id: string): string {
  return id.length > 12 ? id.slice(0, 12) : id;
}

/** 事件详情只取短字段，避免把大 payload（工具结果）塞进侧栏。 */
function summary(payload: Record<string, unknown>): string {
  const entries = Object.entries(payload)
    .filter(
      ([, value]) => typeof value === "string" || typeof value === "number" || typeof value === "boolean",
    )
    .slice(0, 3);
  if (!entries.length) return "";
  return entries
    .map(([key, value]) => {
      const text = String(value);
      return `${key}=${text.length > 48 ? `${text.slice(0, 48)}…` : text}`;
    })
    .join(" · ");
}
