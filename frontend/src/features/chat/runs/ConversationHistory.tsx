import {Button} from "@prism/ui";
import {ChevronDown, ChevronRight, History, CircleCheck, CircleAlert, CircleStop, Clock} from "lucide-react";
import {useEffect, useState} from "react";
import {api} from "../../../api";
import {usePreferences} from "../../../preferences/Preferences";
import type {Page, Run} from "../../../types";
import {Timeline} from "./RunCenter";
import "./conversation-history.css";

const limit = 10;

function RunSummary({run}: {run: Run}) {
  const {t} = usePreferences();
  const elapsed = run.finished_at ? Date.parse(run.finished_at) - Date.parse(run.started_at) : NaN;
  const [Icon, label] =
    run.status === "succeeded"
      ? ([CircleCheck, t("已完成")] as const)
      : run.status === "failed"
        ? ([CircleAlert, t("任务执行失败")] as const)
        : run.status === "cancelled"
          ? ([CircleStop, t("已取消")] as const)
          : ([
              Clock,
              run.status === "running"
                ? t("运行中")
                : run.status === "waiting_approval"
                  ? t("等待审批")
                  : run.status,
            ] as const);
  return (
    <span className="history-run-summary" data-status={run.status}>
      <strong>
        <Icon size={14} aria-hidden="true" />
        {label}
      </strong>
      {elapsed >= 0 && <span>{t("执行耗时 {0} 秒", (elapsed / 1000).toFixed(3))}</span>}
      {run.tool_calls > 0 && <span>{t("{0} 次工具调用", run.tool_calls)}</span>}
    </span>
  );
}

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
        return (
          <section key={run.id}>
            <Button
              variant="text"
              size="small"
              aria-expanded={open}
              icon={<Icon size={14} aria-hidden="true" />}
              onClick={() => select(open ? "" : run.id)}
            >
              <time dateTime={run.started_at}>{new Date(run.started_at).toLocaleString()}</time>
              <RunSummary run={run} />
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
        <div className="chat-tools-nav history-pagination">
          <Button size="small" disabled={!offset} onClick={() => setOffset(offset - limit)}>
            {t("上一页")}
          </Button>
          <small>{t("第 {0} 页，共 {1} 页", offset / limit + 1, Math.ceil(page.total / limit))}</small>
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

export function ConversationHistory({conversationId, latest}: {conversationId: string; latest?: Run}) {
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
      {!open && latest && <RunSummary run={latest} />}
      {!open && latest && (latest.status === "failed" || latest.status === "cancelled") && (
        <div className="history-stop" title={latest.error_message || latest.error_code || undefined}>
          {t("停止原因：{0}", latest.error_message || latest.error_code || t("未记录停止原因"))}
        </div>
      )}
      {open && <HistoryPage conversationId={conversationId} />}
    </section>
  );
}
