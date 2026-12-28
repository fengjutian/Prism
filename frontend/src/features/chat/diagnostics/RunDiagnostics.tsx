import type {Translate} from "../../../preferences/translator";
import {usePreferences} from "../../../preferences/Preferences";
import {Button, Disclosure, DisclosureSummary, Tag} from "@prism/ui";
import {useState} from "react";
import type {RunEvent} from "../../../types";

const messages = {
  stalled: (t: Translate) => t("执行停滞，检查重复调用的参数和结果"),
  repeated: (t: Translate) => t("同名工具连续失败，比较调用参数和错误码"),
  noProgress: (t: Translate) => t("未完成项没有减少，已停止补做"),
  limit: (t: Translate) => t("补做达到上限，检查剩余任务"),
  stopped: (t: Translate) => t("已停止补做，检查停止原因"),
  gap: (t: Translate) => t("交付证据不足，核对产物和复测记录"),
  validation: (t: Translate) => t("验收未通过，核对测试结果"),
  incomplete: (t: Translate) => t("交付未完成，检查剩余验收项"),
  test: (t: Translate) => t("缺少测试证据，核对测试执行记录"),
  visual: (t: Translate) => t("网站交付证据不足，核对页面与视觉复测"),
  review: (t: Translate) => t("独立复核仍有未完成项"),
  diagnosis: (t: Translate) => t("执行诊断"),
  cause: (t: Translate) => t("失败原因分类"),
  replan: (t: Translate) => t("请求重新规划"),
  supplement: (t: Translate) => t("请求补做"),
  verified: (t: Translate) => t("修复后原命令复测通过"),
} as const;
type Kind = keyof typeof messages;
type Finding = {kind: Kind; first: number; last: number; count: number; tool?: string; category?: string};
const actions = new Set<Kind>(["replan", "supplement", "verified"]);
const pageSize = 8;

export function diagnoseRun(events: RunEvent[]) {
  const findings: Finding[] = [];
  let streak: Finding | undefined;
  let delivery: number | undefined;
  events.forEach(({type, payload: p}, index) => {
    const tool = typeof p.tool === "string" ? p.tool : undefined;
    const category =
      typeof p.category === "string" && /^[a-z_]{1,40}$/.test(p.category) ? p.category : undefined;
    const record = (kind: Kind) => findings.push({kind, first: index, last: index, count: 1, tool, category});
    if (type === "tool.result" || type === "tool.interrupted") {
      if (!tool || (p.status !== "failed" && p.status !== "error")) {
        streak = undefined;
      } else {
        if (!streak || streak.tool !== tool)
          streak = {kind: "repeated", first: index, last: index, count: 0, tool};
        streak.last = index;
        streak.count++;
        if (streak.count === 3) findings.push(streak);
      }
      return;
    }
    switch (type) {
      case "task.stalled":
        record("stalled");
        break;
      case "task.diagnosis":
        record("diagnosis");
        break;
      case "task.root_cause":
        record("cause");
        break;
      case "task.replan":
        streak = undefined;
        record("replan");
        break;
      case "task.supplement":
        record("supplement");
        break;
      case "task.supplement_stopped":
        record(p.reason === "no_progress" ? "noProgress" : p.reason === "limit" ? "limit" : "stopped");
        break;
      case "task.fix_verified":
        streak = undefined;
        record("verified");
        break;
      case "task.evidence_gap":
        record("gap");
        break;
      case "artifact.validation":
      case "task.validation":
        if (p.passed === false || p.status === "failed") record("validation");
        break;
      case "task.delivery": {
        delivery = index;
        if (p.status !== "incomplete") break;
        const reasons = Array.isArray(p.reasons) ? p.reasons : [];
        const before = findings.length;
        if (reasons.includes("missing_test_evidence")) record("test");
        if (reasons.includes("missing_replica_evidence")) record("visual");
        if (reasons.includes("review_gap")) record("review");
        if (reasons.includes("evidence_gap")) record("gap");
        if (findings.length === before) record("incomplete");
        break;
      }
    }
  });
  return {findings, delivery};
}

export function RunDiagnostics({events, jump}: {events: RunEvent[]; jump: (index: number) => void}) {
  const {t} = usePreferences();
  const [page, setPage] = useState(0);
  const [open, setOpen] = useState(false);
  const {findings, delivery} = diagnoseRun(events);
  const issues = findings.filter((f) => !actions.has(f.kind)).length;
  const lastPage = Math.max(0, Math.ceil(findings.length / pageSize) - 1);
  const current = Math.min(page, lastPage);
  const status = delivery === undefined ? null : events[delivery].payload.status;
  const endpoint = (index: number) => (
    <Button size="small" onClick={() => jump(index)}>
      #{events[index].seq}
    </Button>
  );
  if (!findings.length && delivery === undefined) return null;
  return (
    <Disclosure onToggle={(e) => setOpen(e.currentTarget.open)}>
      <DisclosureSummary>
        {t("诊断与纠错")} · {t("线索")} {issues} · {t("动作")} {findings.length - issues}
      </DisclosureSummary>
      {open && (
        <>
          {delivery !== undefined && (
            <div>
              {t("最近交付结论")} ·{" "}
              {status === "verified" ? t("已验证") : status === "incomplete" ? t("未完成") : t("未确认")}{" "}
              {endpoint(delivery)}
            </div>
          )}
          {findings.slice(current * pageSize, (current + 1) * pageSize).map((f) => (
            <div key={f.first + "-" + f.kind} style={{marginBlock: 10, overflowWrap: "anywhere"}}>
              <Tag color={f.kind === "verified" ? "green" : actions.has(f.kind) ? "blue" : "orange"}>
                {actions.has(f.kind) ? t("纠错") : t("线索")}
              </Tag>{" "}
              {messages[f.kind](t)}
              {f.tool && (
                <div>
                  <code>{f.tool}</code>
                  {f.count > 1 && ` × ${f.count}`}
                </div>
              )}
              {f.category && <small>{f.category} </small>}
              {endpoint(f.first)}
              {f.last !== f.first && <> → {endpoint(f.last)}</>}
            </div>
          ))}
          {lastPage > 0 && (
            <div className="chat-tools-nav">
              <Button size="small" disabled={!current} onClick={() => setPage(current - 1)}>
                {t("上一组")}
              </Button>
              {current + 1} / {lastPage + 1}
              <Button size="small" disabled={current === lastPage} onClick={() => setPage(current + 1)}>
                {t("下一组")}
              </Button>
            </div>
          )}
        </>
      )}
    </Disclosure>
  );
}
