import {Button, Disclosure, DisclosureSummary, downloadText} from "@prism/ui";
import {useState} from "react";
import {usePreferences} from "../../../preferences/Preferences";
import {deskOwner} from "../tasks/taskState";
import type {Run, RunEvent} from "../../../types";
type Snapshot = {
  time: string;
  run: string;
  seq: number;
  model: string | null;
  status: string;
  iterations: number;
  calls: number;
  events: {seq: number; type: string; time: string; tool?: string; status?: string}[];
};
export function RunSnapshots({
  run,
  events,
  index,
  jump,
}: {
  run: Run;
  events: RunEvent[];
  index: number;
  jump: (i: number) => void;
}) {
  const {t} = usePreferences();
  const owner = deskOwner();
  const key = "prism:run-snap:" + JSON.stringify([owner, run.id]);
  const [saved, set] = useState<Snapshot[]>(() => {
    try {
      const v = JSON.parse(localStorage.getItem(key) ?? "[]");
      return Array.isArray(v) ? v : [];
    } catch {
      return [];
    }
  });
  const [note, report] = useState("");
  const [offset, move] = useState(0);
  function update(rows: Snapshot[]) {
    try {
      localStorage.setItem(key, JSON.stringify(rows));
      set(rows);
      report(t("已更新本机快照"));
    } catch {
      report(t("存储空间不足，请删除旧快照"));
    }
  }
  function capture() {
    const snapshot: Snapshot = {
      time: new Date().toISOString(),
      run: run.id,
      seq: events[index].seq,
      model: run.model,
      status: run.status,
      iterations: run.iterations,
      calls: run.tool_calls,
      events: events.slice(0, index + 1).map((e) => ({
        seq: e.seq,
        type: e.type,
        time: e.created_at,
        tool: typeof e.payload.tool === "string" ? e.payload.tool : undefined,
        status: typeof e.payload.status === "string" ? e.payload.status : undefined,
      })),
    };
    update([snapshot, ...saved].slice(0, 10));
  }
  return (
    <Disclosure>
      <DisclosureSummary>
        {t("执行时间线 · {0} 个事件 · {1} 个快照", events.length, saved.length)}
      </DisclosureSummary>
      <small>
        {t("快照包含当前运行统计和截至选中节点的事件摘要。本机保留最近 10 份，不包含工具参数或文件内容。")}
      </small>
      <div className="chat-tools-nav">
        <Button size="small" disabled={!owner} onClick={capture}>
          {t("保存当前快照")}
        </Button>
        <Button size="small" disabled={!offset} onClick={() => move(Math.max(0, offset - 30))}>
          {t("上一页")}
        </Button>
        <Button size="small" disabled={offset + 30 >= events.length} onClick={() => move(offset + 30)}>
          {t("下一页")}
        </Button>
      </div>
      {note && <small role="status">{note}</small>}
      {saved.map((s) => (
        <div key={s.time} className="chat-tools-nav">
          <small>
            {new Date(s.time).toLocaleString()} · #{s.seq} · {s.status}
          </small>
          <Button
            size="small"
            onClick={() => {
              const i = events.findIndex((e) => e.seq === s.seq);
              if (i >= 0) {
                jump(i);
                move(Math.floor(i / 30) * 30);
              }
            }}
          >
            {t("定位")}
          </Button>
          <Button
            size="small"
            onClick={() =>
              downloadText(JSON.stringify(s, null, 2), "snapshot-" + s.seq + ".json", "application/json")
            }
          >
            {t("导出")}
          </Button>
          <Button size="small" onClick={() => update(saved.filter((v) => v !== s))}>
            {t("删除")}
          </Button>
        </div>
      ))}
      <div className="chat-reference-list">
        {events.slice(offset, offset + 30).map((e, i) => (
          <Button
            size="small"
            type={index === i + offset ? "primary" : "text"}
            key={e.id}
            onClick={() => jump(i + offset)}
          >
            #{e.seq} · {new Date(e.created_at).toLocaleTimeString()} · {e.type} {String(e.payload.tool ?? "")}
          </Button>
        ))}
      </div>
    </Disclosure>
  );
}
