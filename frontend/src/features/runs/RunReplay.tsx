import {Button, confirmDialog} from "@prism/ui";
import {useEffect, useState} from "react";
import {request} from "../../api";
import {usePreferences} from "../../preferences/Preferences";
import {time} from "../../shared/format";
import {useAuth} from "../../stores/auth";

type Frame = {seq: number; at: string; type: string; fields: Record<string, string | number | boolean>};
type Page = {frames: Frame[]; next_after: number | null; checkpoint_revision: string | null};

export function RunReplay({runId, onBranch}: {runId: string; onBranch?: (id: string) => Promise<void>}) {
  const {t, language} = usePreferences();
  const writable = useAuth((s) => s.me?.permissions.includes("write:agents"));
  const [page, setPage] = useState<Page>();
  const [index, setIndex] = useState(0);
  const [playing, play] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [branch, setBranch] = useState("");
  const path = `/runs/${encodeURIComponent(runId)}`;
  const count = page?.frames.length ?? 0;
  const frame = page?.frames[index];
  const revision = page?.checkpoint_revision;
  const more = page?.next_after != null;
  useEffect(() => {
    if (!playing) return;
    const timer = window.setTimeout(() => {
      if (index + 1 < count) setIndex(index + 1);
      else play(false);
    }, 1000);
    return () => window.clearTimeout(timer);
  }, [playing, count, index]);
  async function perform(action: () => Promise<void>) {
    if (busy) return;
    setBusy(true);
    setError("");
    play(false);
    try {
      await action();
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }
  function load(append: boolean) {
    return perform(async () => {
      const next = await request<Page>(`${path}/replay?after=${append ? page?.next_after : 0}`);
      setPage(append && page ? {...next, frames: [...page.frames, ...next.frames]} : next);
      if (!append) setIndex(0);
      else if (next.frames.length) setIndex(count);
    });
  }
  function fork() {
    return perform(async () => {
      if (
        !revision ||
        !(await confirmDialog({title: t("复制会话和阶段计划到新分支？不会重新执行工具或复制审批。")}))
      )
        return;
      const result = await request<{conversation_id: string}>(
        `${path}/checkpoint/branch?revision=${encodeURIComponent(revision)}`,
        {method: "POST"},
      );
      setBranch(result.conversation_id);
    });
  }
  return (
    <section className="run-detail-section">
      <div className="run-detail-section-head">
        <h3>{t("运行回放")}</h3>
        <Button size="small" loading={busy} disabled={busy} onClick={() => void load(false)}>
          {page ? t("更新回放") : t("查看回放")}
        </Button>
      </div>
      <p className="run-detail-hint">{t("回放仅显示事件摘要，不会执行工具。")}</p>
      {error && <p role="alert">{error}</p>}
      {page && !count && <p>{t("暂无事件")}</p>}
      {frame && (
        <>
          <div style={{display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center"}}>
            <Button
              size="small"
              disabled={busy || !index}
              onClick={() => {
                play(false);
                setIndex(index - 1);
              }}
            >
              {t("上一步")}
            </Button>
            <Button
              size="small"
              disabled={busy || count < 2}
              onClick={() => {
                if (!playing && index === count - 1) setIndex(0);
                play(!playing);
              }}
            >
              {playing ? t("暂停回放") : t("回放")}
            </Button>
            <Button
              size="small"
              disabled={busy || index + 1 >= count}
              onClick={() => {
                play(false);
                setIndex(index + 1);
              }}
            >
              {t("下一步")}
            </Button>
            {more && (
              <Button size="small" disabled={busy} onClick={() => void load(true)}>
                {t("加载更多事件")}
              </Button>
            )}
            <span className="run-detail-hint">{t("第 {0} 个事件，共已加载 {1} 个", index + 1, count)}</span>
          </div>
          <div style={{marginBlock: 12, overflowWrap: "anywhere"}}>
            <strong>
              #{frame.seq} · {frame.type}
            </strong>{" "}
            <time dateTime={frame.at}>{time(frame.at, language)}</time>
            {Object.entries(frame.fields).map(([key, value]) => (
              <div key={key}>
                <code>{key}</code> · {String(value)}
              </div>
            ))}
          </div>
        </>
      )}
      {branch && onBranch ? (
        <Button disabled={busy} onClick={() => void perform(() => onBranch(branch))}>
          {t("打开分支会话")}
        </Button>
      ) : (
        writable &&
        revision &&
        onBranch && (
          <Button disabled={busy} onClick={() => void fork()}>
            {t("从检查点创建分支")}
          </Button>
        )
      )}
    </section>
  );
}
