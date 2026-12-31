import {Button} from "@prism/ui";
import {ChevronDown, ChevronRight, History} from "lucide-react";
import {useEffect, useState} from "react";
import {api} from "../../../api";
import {usePreferences} from "../../../preferences/Preferences";
import type {Page, Run} from "../../../types";
import {Timeline} from "./RunCenter";
import "./conversation-history.css";

const limit = 10;

function HistoryPage({conversationId}: {conversationId: string}) {
  const {t} = usePreferences();
  const [offset, setOffset] = useState(0);
  const [revision, refresh] = useState(0);
  const [page, setPage] = useState<Page<Run>>();
  const [failed, setFailed] = useState(false);
  const [selected, select] = useState("");

  // biome-ignore lint/correctness/useExhaustiveDependencies: revision retries the same page.
  useEffect(() => {
    let active = true;
    setFailed(false);
    setPage(undefined);
    api.runs({conversation_id: conversationId, limit, offset}).then(
      (result) => {
        if (!active) return;
        setPage(result);
        select(result.items[0]?.id ?? "");
      },
      () => active && setFailed(true),
    );
    return () => {
      active = false;
    };
  }, [conversationId, offset, revision]);

  if (failed)
    return (
      <div role="alert">
        {t("运行数据读取失败，请刷新重试。")}
        <Button size="small" onClick={() => refresh((n) => n + 1)}>
          {t("重试")}
        </Button>
      </div>
    );
  if (!page) return <small role="status">{t("加载中…")}</small>;
  return (
    <div className="conversation-history-list">
      {!page.items.length && <small>{t("还没有执行记录。")}</small>}
      {page.items.map((run) => {
        const open = selected === run.id;
        const Icon = open ? ChevronDown : ChevronRight;
        const elapsed = run.finished_at ? Date.parse(run.finished_at) - Date.parse(run.started_at) : NaN;
        const status =
          run.status === "succeeded"
            ? t("已完成")
            : run.status === "cancelled"
              ? t("已取消")
              : run.status === "failed"
                ? t("任务执行失败")
                : run.status === "running"
                  ? t("运行中")
                  : run.status;
        return (
          <section key={run.id}>
            <Button
              variant="text"
              size="small"
              aria-expanded={open}
              icon={<Icon size={14} aria-hidden="true" />}
              onClick={() => select(open ? "" : run.id)}
            >
              {new Date(run.started_at).toLocaleString()} · {status}
              {Number.isFinite(elapsed) && (
                <> · {t("执行耗时 {0} 秒", (Math.max(0, elapsed) / 1000).toFixed(3))}</>
              )}
            </Button>
            {open && (
              <div className="conversation-history-detail">
                {(run.status === "failed" || run.status === "cancelled") && (
                  <p>
                    {t("停止原因：{0}", run.error_message || run.error_code || t("未记录停止原因"))}
                    {run.error_message && run.error_code && <code> {run.error_code}</code>}
                  </p>
                )}
                <Timeline run={run} />
              </div>
            )}
          </section>
        );
      })}
      {(offset > 0 || page.total > limit) && (
        <div className="chat-tools-nav">
          <Button size="small" disabled={!offset} onClick={() => setOffset(offset - limit)}>
            {t("上一页")}
          </Button>
          <Button
            size="small"
            disabled={offset + limit >= page.total}
            onClick={() => setOffset(offset + limit)}
          >
            {t("下一页")}
          </Button>
        </div>
      )}
    </div>
  );
}

export function ConversationHistory({conversationId}: {conversationId: string}) {
  const {t} = usePreferences();
  const [open, toggle] = useState(false);
  return (
    <section className="conversation-history">
      <Button
        variant="text"
        size="small"
        aria-expanded={open}
        icon={<History size={15} aria-hidden="true" />}
        onClick={() => toggle(!open)}
      >
        {t("执行记录")}
        {open ? <ChevronDown size={14} aria-hidden="true" /> : <ChevronRight size={14} aria-hidden="true" />}
      </Button>
      {open && <HistoryPage conversationId={conversationId} />}
    </section>
  );
}
