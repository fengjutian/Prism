import {History} from "lucide-react";
import {Button, Empty, Spin, Tag, Text} from "@prism/ui";
import {usePreferences} from "../../preferences/Preferences";
import {duration} from "./format";
import type {BrowserManagement, BrowserPreviewTarget} from "./types";

export function BrowserHistoryList({
  info,
  loading,
  expanded,
  onExpandedChange,
  onPreview,
}: {
  info: BrowserManagement | null;
  loading: boolean;
  expanded: number | null;
  onExpandedChange: (startedAt: number | null) => void;
  onPreview: (target: BrowserPreviewTarget) => void;
}) {
  const {t} = usePreferences();
  return (
    <div className="browser-stack">
      <Text type="secondary">
        {t("仅显示本进程最近保留的最多 50 个已断开会话，每个会话最多展示 30 条动作。服务重启后清空。")}
      </Text>
      {loading && !info && (
        <p role="status" className="muted">
          <Spin size="small" /> {t("正在加载浏览器环境")}
        </p>
      )}
      {!loading && !info?.history.length && <Empty description={t("暂无已断开的会话")} />}
      {!!info?.history.length && (
        <ul className="browser-history-list">
          {info.history.map((row) => {
            const id = row.last_screenshot?.artifact_id;
            const open = expanded === row.started_at;
            return (
              <li key={row.started_at} className="browser-row browser-history">
                <span className="browser-row-icon browser-history-icon">
                  <History size={18} aria-hidden />
                </span>
                <div className="browser-history-copy">
                  <div className="browser-history-title">
                    <strong>{row.profile}</strong>
                    <Tag>{duration(row.ended_at - row.started_at)}</Tag>
                  </div>
                  <span className="browser-history-meta">
                    {new Date(row.started_at * 1000).toLocaleString()} —{" "}
                    {new Date(row.ended_at * 1000).toLocaleString()}
                  </span>
                </div>
                <div className="browser-history-actions">
                  <Button
                    size="small"
                    disabled={!row.actions.length}
                    onClick={() => onExpandedChange(open ? null : row.started_at)}
                  >
                    {t("操作记录（{0}）", row.actions.length)}
                  </Button>
                  {id && (
                    <Button
                      size="small"
                      onClick={() => onPreview({id, path: row.last_screenshot?.path ?? "screenshot.png"})}
                    >
                      {t("最近截图")}
                    </Button>
                  )}
                </div>
                {open && (
                  <ol className="browser-history-events">
                    {row.actions.map((event) => (
                      <li key={event.at}>
                        <span>{new Date(event.at * 1000).toLocaleTimeString()}</span>
                        <span>{event.action}</span>
                      </li>
                    ))}
                  </ol>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
