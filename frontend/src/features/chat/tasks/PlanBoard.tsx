import {Button, Disclosure, DisclosureSummary, Progress, Tag, Tree, type TreeNode} from "@prism/ui";
import {useCallback, useEffect, useMemo, useState} from "react";
import {api} from "../../../api";
import {usePreferences} from "../../../preferences/Preferences";
import {usePolling} from "../../../shared/usePolling";
import {
  blockingStages,
  parseHandoff,
  parsePlan,
  planProgress,
  type Handoff,
  type Plan,
  type PlanStage,
  type PlanStageStatus,
  type PlanTreeNode,
} from "./planState";
import "./plan-board.css";

const STAGE_COLORS: Record<PlanStageStatus, "default" | "processing" | "success" | "warning" | "error"> = {
  pending: "default",
  running: "processing",
  passed: "success",
  repair: "warning",
  blocked: "error",
  skipped: "default",
};

const PLAN_COLORS: Record<string, "default" | "processing" | "success" | "warning" | "error"> = {
  planning: "default",
  executing: "processing",
  passed: "success",
  blocked: "error",
  repair: "warning",
};

function treeTitle(node: PlanTreeNode): string {
  return node.title || node.id;
}

function toTreeNode(node: PlanTreeNode): TreeNode {
  return {
    key: node.id || node.title,
    title: treeTitle(node),
    children: node.children.map((child) => toTreeNode(child)),
  };
}

/**
 * 执行计划面板：把目标计划显示成「阶段 + 任务树」，并支持跨会话交接。
 *
 * 数据有两个来源：
 *
 * - `GET /api/v1/goal-plans?conversation_id=…`——计划**表**。表是交接的锚点：
 *   审批续跑、换会话之后，靠 `plan_id` 认得出还是同一个目标。
 * - `GET /api/v1/run-logs?event_type=task.goal_plan`——运行**事件流**。落表之前
 *   留下的计划只在这儿，所以表里查不到时要退回它。
 *
 * 交接（backlog 232）把计划挪到另一个会话，并把「目标、已确认成果、未完成步骤、
 * 限制」一起带过去，新会话据此接着做，不重复已经完成的写入。
 */
export function PlanBoard({
  conversationId,
  onError,
}: {
  conversationId: string;
  onError: (error: unknown) => void;
}) {
  const {t} = usePreferences();
  const [plan, setPlan] = useState<Plan | null>(null);
  const [planId, setPlanId] = useState("");
  const [handoff, setHandoff] = useState<Handoff | null>(null);
  const [loading, setLoading] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [runId, setRunId] = useState("");
  const [targets, setTargets] = useState<{id: string; title: string}[]>([]);
  const [busy, setBusy] = useState(false);

  const loadFromEvents = useCallback(async () => {
    const runs = await api.runs({conversation_id: conversationId, limit: 1});
    const latest = runs.items[0]?.id ?? "";
    setRunId(latest);
    if (!latest) {
      setPlan(null);
      setLoaded(true);
      return;
    }
    const page = await api.runLogs({runId: latest, eventType: "task.goal_plan", limit: 1, offset: 0});
    setPlan(parsePlan(page.items[0]?.payload?.plan));
    setLoaded(true);
  }, [conversationId]);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const rows = await api.goalPlans({conversation_id: conversationId, limit: 1});
      const row = rows.items[0];
      if (!row) {
        // 表里没有：这份计划是落表之前留下的，去事件流里找。
        await loadFromEvents();
        return;
      }
      const detail = await api.goalPlan(row.plan_id);
      setPlanId(detail.plan_id);
      setPlan(parsePlan(detail.plan));
      setHandoff(parseHandoff(detail.handoff));
      setLoaded(true);
    } catch {
      try {
        await loadFromEvents();
      } catch (fallbackError) {
        onError(fallbackError);
      }
    } finally {
      setLoading(false);
    }
  }, [conversationId, loadFromEvents, onError]);

  const settled = plan?.status === "passed" || plan?.status === "blocked";
  const refresh = usePolling(load, 5000, !settled);

  const loadTargets = useCallback(async () => {
    try {
      const conversation = await api.conversation(conversationId);
      const page = await api.conversations(conversation.agent_id);
      setTargets(
        page.items
          .filter((item) => item.id !== conversationId)
          .map((item) => ({id: item.id, title: item.title || item.id})),
      );
    } catch (error) {
      onError(error);
    }
  }, [conversationId, onError]);

  const handoffTo = useCallback(
    async (target: string) => {
      if (!planId || !target) return;
      setBusy(true);
      try {
        const handoffPackage = await api.handoffGoalPlan(planId, target);
        setHandoff(parseHandoff(handoffPackage));
        await refresh();
      } catch (error) {
        onError(error);
      } finally {
        setBusy(false);
      }
    },
    [planId, onError, refresh],
  );

  // 目标会话只在这个 Agent 的会话里选；计划换了一份就重新取一次。
  useEffect(() => {
    if (!planId) return;
    void loadTargets();
  }, [planId, loadTargets]);

  const progress = useMemo(() => planProgress(plan?.stages ?? []), [plan]);
  const treeData = useMemo(() => (plan?.tree ? [toTreeNode(plan.tree)] : []), [plan]);
  const stageTitle = useCallback(
    (id: string) => plan?.stages.find((stage) => stage.id === id)?.title || id,
    [plan],
  );

  if (!loaded) {
    return (
      <section className="plan-board">
        <small role="status">{t("加载中…")}</small>
      </section>
    );
  }

  if (!plan) {
    return (
      <section className="plan-board">
        <header className="plan-board-head">
          <strong>{t("执行计划")}</strong>
          <Button size="small" disabled={loading} onClick={() => void refresh()}>
            {t("刷新")}
          </Button>
        </header>
        <small>{t("本次运行没有分阶段计划。")}</small>
        {runId && <small className="muted">{t("运行 {0}", runId)}</small>}
      </section>
    );
  }

  return (
    <section className="plan-board">
      <header className="plan-board-head">
        <strong>{t("执行计划")}</strong>
        <Tag color={PLAN_COLORS[plan.status] ?? "default"}>{t(statusLabel(plan.status))}</Tag>
        <Button size="small" disabled={loading} onClick={() => void refresh()}>
          {t("刷新")}
        </Button>
      </header>
      {plan.goal && <p className="plan-board-goal">{t("目标：{0}", plan.goal)}</p>}
      <Progress
        percent={progress.percent}
        size="small"
        status={plan.status === "blocked" ? "exception" : plan.status === "passed" ? "success" : "normal"}
      />
      <small>
        {t("已通过 {0} / {1} 个阶段", progress.passed, progress.total)}
        {plan.repair_rounds > 0 ? ` · ${t("补做 {0} 轮", plan.repair_rounds)}` : ""}
      </small>

      {plan.stages.length > 0 && (
        <ol className="plan-stages">
          {plan.stages.map((stage, index) => (
            <PlanStageRow
              key={stage.id}
              stage={stage}
              index={index}
              stages={plan.stages}
              titleOf={stageTitle}
            />
          ))}
        </ol>
      )}

      {treeData.length > 0 && (
        <>
          <strong>{t("任务树")}</strong>
          {plan.tree?.error && <Tag color="warning">{t("结构有问题：{0}", plan.tree.error)}</Tag>}
          {(plan.tree?.truncated_depth || plan.tree?.truncated_nodes) && (
            <small>{t("任务树已按预算截断，看到的不是模型的全部拆解。")}</small>
          )}
          <Tree treeData={treeData} defaultExpandedKeys={treeData.map((node) => node.key)} />
        </>
      )}

      {plan.steps.length > 0 && (
        <Disclosure>
          <DisclosureSummary>{t("执行步骤 {0} 条", plan.steps.length)}</DisclosureSummary>
          <ol className="plan-steps">
            {plan.steps.map((step) => (
              <li key={step}>{step}</li>
            ))}
          </ol>
        </Disclosure>
      )}

      {planId && (
        <section className="plan-handoff">
          <strong>{t("跨会话交接")}</strong>
          <small>
            {t("把这份计划交给另一个会话：目标、已确认成果、未完成步骤和限制一起过去，不重复已完成的写入。")}
          </small>
          {handoff && (
            <small className="muted">
              {t("已确认 {0} 项，未完成 {1} 项", handoff.confirmed.length, handoff.remaining.length)}
              {handoff.nextStage ? ` · ${t("下一步：{0}", handoff.nextStage)}` : ""}
            </small>
          )}
          {handoff && handoff.confirmed.length > 0 && (
            <Disclosure>
              <DisclosureSummary>{t("已确认成果 {0} 项", handoff.confirmed.length)}</DisclosureSummary>
              <ul className="plan-evidence">
                {handoff.confirmed.map((item) => (
                  <li key={item}>{item}</li>
                ))}
              </ul>
            </Disclosure>
          )}
          <div className="plan-handoff-row">
            {targets.length > 0 ? (
              targets.slice(0, 8).map((item) => (
                <Button key={item.id} size="small" disabled={busy} onClick={() => void handoffTo(item.id)}>
                  {item.title}
                </Button>
              ))
            ) : (
              <small className="muted">{t("这个 Agent 下没有别的会话可交接。")}</small>
            )}
          </div>
        </section>
      )}
    </section>
  );
}

function PlanStageRow({
  stage,
  index,
  stages,
  titleOf,
}: {
  stage: PlanStage;
  index: number;
  stages: PlanStage[];
  titleOf: (id: string) => string;
}) {
  const {t} = usePreferences();
  const waiting = blockingStages(stage, stages);
  return (
    <li className={`plan-stage is-${stage.status}`}>
      <div className="plan-stage-head">
        <span>
          {index + 1}. {stage.title}
        </span>
        <Tag color={STAGE_COLORS[stage.status]}>{t(stageLabel(stage.status))}</Tag>
        {stage.verdict && <Tag color={verdictColor(stage.verdict)}>{t(verdictLabel(stage.verdict))}</Tag>}
      </div>
      {stage.criteria.length > 0 && (
        <ul className="plan-criteria">
          {stage.criteria.map((item) => (
            <li key={item}>{item}</li>
          ))}
        </ul>
      )}
      {stage.depends_on.length > 0 && (
        <small className="muted">
          {t("依赖：{0}", stage.depends_on.map((id) => titleOf(id)).join("、"))}
          {waiting.length > 0 ? t("（{0} 尚未通过）", waiting.map((id) => titleOf(id)).join("、")) : ""}
        </small>
      )}
      {stage.evidence.length > 0 && (
        <Disclosure>
          <DisclosureSummary>{t("验收证据 {0} 条", stage.evidence.length)}</DisclosureSummary>
          <ul className="plan-evidence">
            {stage.evidence.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        </Disclosure>
      )}
      {stage.note && <small className="muted">{stage.note}</small>}
    </li>
  );
}

function statusLabel(status: string): string {
  switch (status) {
    case "executing":
      return "执行中";
    case "passed":
      return "全部通过";
    case "blocked":
      return "已阻塞";
    case "repair":
      return "补做中";
    default:
      return "规划中";
  }
}

function stageLabel(status: PlanStageStatus): string {
  switch (status) {
    case "running":
      return "进行中";
    case "passed":
      return "已通过";
    case "repair":
      return "补做中";
    case "blocked":
      return "已阻塞";
    case "skipped":
      return "已跳过";
    default:
      return "待开始";
  }
}

function verdictLabel(verdict: string): string {
  switch (verdict) {
    case "pass":
      return "验收通过";
    case "insufficient":
      return "证据不足";
    case "blocked":
      return "验收阻塞";
    default:
      return verdict;
  }
}

function verdictColor(verdict: string): "success" | "warning" | "error" | "default" {
  switch (verdict) {
    case "pass":
      return "success";
    case "insufficient":
      return "warning";
    case "blocked":
      return "error";
    default:
      return "default";
  }
}
