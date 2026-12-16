import {Disclosure, DisclosureSummary} from "@prism/ui";
import {Button, Pagination} from "@prism/ui";
import {useEffect, useState} from "react";
import {api} from "../../../api";
import {usePreferences} from "../../../preferences/Preferences";
import {time} from "../../../shared/format";
import type {IndexJob, Page} from "../../../types";

const pageSize = 20;

const sourceLabels = {
  original_file: "原件",
  existing_text: "现有文本",
  submitted_text: "提交的文本",
} as const;

const statusLabels: Record<string, string> = {
  pending: "待处理",
  running: "处理中",
  succeeded: "成功",
  failed: "失败",
};

export function KnowledgeIndexHistory({baseId}: {baseId: string}) {
  const {t, language} = usePreferences();
  const [open, setOpen] = useState(false);
  const [offset, setOffset] = useState(0);
  const [refresh, setRefresh] = useState(0);
  const [page, setPage] = useState<Page<IndexJob> | null>(null);
  const [failed, setFailed] = useState(false);

  // biome-ignore lint/correctness/useExhaustiveDependencies: Refresh must refetch even when the page offset is unchanged.
  useEffect(() => {
    if (!open) return;
    let active = true;
    void api.knowledgeIndexJobs(baseId, offset, pageSize).then(
      (result) => {
        if (active) setPage(result);
      },
      () => {
        if (active) setFailed(true);
      },
    );
    return () => {
      active = false;
    };
  }, [baseId, offset, open, refresh]);

  function reload(nextOffset: number) {
    setPage(null);
    setFailed(false);
    setOffset(nextOffset);
    setRefresh((value) => value + 1);
  }

  return (
    <Disclosure onToggle={(event) => setOpen(event.currentTarget.open)}>
      <DisclosureSummary>{t("索引任务历史")}</DisclosureSummary>
      <Button size="small" onClick={() => reload(0)}>
        {t("刷新")}
      </Button>
      {failed && <p role="alert">{t("无法加载索引任务历史。")}</p>}
      {!failed && !page && <p role="status">{t("加载中")}</p>}
      {page && (
        <>
          {page.items.length ? (
            <ul>
              {page.items.map((job) => (
                <li key={job.id}>
                  {job.filename} · {time(job.started_at ?? job.created_at, language)} ·{" "}
                  {t(statusLabels[job.status] ?? job.status)} ·{" "}
                  {t(job.input_source ? sourceLabels[job.input_source] : "输入来源未记录")}
                  {job.error && <div>{job.error}</div>}
                </li>
              ))}
            </ul>
          ) : (
            <p>{t("没有索引任务。")}</p>
          )}
          <Pagination
            current={Math.floor(offset / pageSize) + 1}
            pageSize={pageSize}
            pageSizeOptions={[pageSize]}
            total={page.total}
            onChange={(current) => reload((current - 1) * pageSize)}
          />
        </>
      )}
    </Disclosure>
  );
}
