import {Button, Drawer, Popconfirm, Spin} from "@prism/ui";
import {useEffect, useState} from "react";
import {api, request} from "../../../api";
import {usePreferences} from "../../../preferences/Preferences";
import type {ContextBreakdown} from "../../../types";

type Files = {name: string; text: string}[];
export function CanvasHistory({
  path,
  restore,
  disabled,
}: {
  path: string;
  restore: (files: Files) => void;
  disabled: boolean;
}) {
  const {t} = usePreferences();
  const [open, toggle] = useState(false);
  const [versions, list] = useState<number[]>([]);
  const [revision, choose] = useState<number>();
  const [files, show] = useState<Files>();
  const [error, report] = useState("");
  // 只在「路径 / 是否展开 / 看第几版」变化时重新取历史；
  // t 随语言切换会换引用，但取数与语言无关，把 t 塞进依赖只会多打一次请求。
  // biome-ignore lint/correctness/useExhaustiveDependencies: 取数只依赖 path/open/revision。
  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    const signal = controller.signal;
    report("");
    show(undefined);
    if (revision === undefined) {
      list([]);
      void request<number[]>(`${path}/history`, {signal})
        .then((v) => {
          if (!signal.aborted) {
            list(v);
            choose(v[0]);
            if (!v.length) report(t("尚无历史版本"));
          }
        })
        .catch((e) => {
          if (!signal.aborted) report(String(e));
        });
    } else {
      void request<{files: Files}>(`${path}/history/${revision}`, {signal})
        .then((v) => {
          if (!signal.aborted) show(v.files);
        })
        .catch((e) => {
          if (!signal.aborted) report(String(e));
        });
    }
    return () => controller.abort();
  }, [path, open, revision]);
  return (
    <>
      <Button
        size="small"
        onClick={() => {
          choose(undefined);
          show(undefined);
          toggle(true);
        }}
      >
        {t("历史版本")}
      </Button>
      <Drawer title={t("画布历史版本")} open={open} onClose={() => toggle(false)}>
        <p>{t("保留最近 20 个历史快照。恢复会替换全部画布文件，并保存为新版本。")}</p>
        <div className="smart-task">
          {versions.map((v) => (
            <Button
              size="small"
              key={v}
              type={v === revision ? "primary" : "text"}
              onClick={() => {
                if (v !== revision) {
                  show(undefined);
                  choose(v);
                }
              }}
            >
              v{v}
            </Button>
          ))}
        </div>
        {error ||
          (!files ? (
            <p role="status">
              <Spin size="small" /> {t("正在加载…")}
            </p>
          ) : (
            <>
              <Popconfirm
                title={t("恢复 v{0} 的全部文件？", revision)}
                onConfirm={() => {
                  if (!disabled) {
                    restore(files);
                    toggle(false);
                  }
                }}
              >
                <Button disabled={disabled}>{t("恢复此版本")}</Button>
              </Popconfirm>
              {files.length === 0 && <p>{t("空画布")}</p>}
              {files.map((f) => (
                <section key={f.name}>
                  <strong>{f.name}</strong>
                  <pre
                    style={{
                      whiteSpace: "pre-wrap",
                      overflowWrap: "anywhere",
                      maxHeight: 300,
                      overflow: "auto",
                    }}
                  >
                    {f.text}
                  </pre>
                </section>
              ))}
            </>
          ))}
      </Drawer>
    </>
  );
}

export function ContextUsage({runId}: {runId: string}) {
  const {t} = usePreferences();
  const [data, set] = useState<Partial<ContextBreakdown> | null>();
  useEffect(() => {
    let valid = true;
    async function load() {
      try {
        let page = await api.runEvents(runId, {limit: 100});
        let offset = Math.max(0, page.total - 100);
        if (offset) page = await api.runEvents(runId, {limit: 100, offset});
        while (valid) {
          const latest = page.items
            .filter((e) => e.type === "model.request" && e.payload.context)
            .sort((a, b) => b.seq - a.seq)[0];
          if (latest || !offset) {
            set((latest?.payload.context as Partial<ContextBreakdown>) ?? null);
            return;
          }
          offset = Math.max(0, offset - 100);
          page = await api.runEvents(runId, {limit: 100, offset});
        }
      } catch {
        if (valid) set(null);
      }
    }
    void load();
    return () => {
      valid = false;
    };
  }, [runId]);
  const tokens = !!data?.budget_tokens && typeof data.used_tokens === "number";
  const used = tokens ? data?.used_tokens : data?.used_chars;
  const total = tokens ? data?.budget_tokens : data?.budget_chars;
  if (!total || typeof used !== "number")
    return (
      <small role="status">
        {data === undefined ? (
          <>
            <Spin size="small" /> {t("读取用量…")}
          </>
        ) : (
          t("暂无上下文预算数据")
        )}
      </small>
    );
  return (
    <div>
      <strong>{t("最近请求 · 消息预算 {0}%", Math.round((100 * used) / total))}</strong>
      <div className="chat-run-meter">
        <div style={{width: `${Math.min(100, (100 * used) / total)}%`}} />
      </div>
      <small>
        {t(
          "{0} / {1} · 剩余 {2} {3}，不含工具定义",
          used.toLocaleString(),
          total.toLocaleString(),
          Math.max(0, total - used).toLocaleString(),
          tokens ? t("Token（估算）") : t("字符"),
        )}
      </small>
    </div>
  );
}
