import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import {api} from "../../api";
import {PlanBoard} from "./PlanBoard";
import {blockingStages, parsePlan, planProgress} from "./planState";

vi.mock("../../preferences/Preferences", () => ({
  usePreferences: () => ({
    language: "zh-CN",
    t: (text: string, ...values: unknown[]) =>
      text.replace(/\{(\d+)\}/g, (_, index) => String(values[Number(index)])),
  }),
}));

const PLAN = {
  goal: "把季度报告做完",
  stages: [
    {
      id: "s1",
      title: "收集资料",
      criteria: ["拿到原始数据"],
      depends_on: [],
      status: "passed",
      attempts: 1,
      verdict: "pass",
      evidence: ["阶段验收通过：收集资料"],
      note: "",
    },
    {
      id: "s2",
      title: "写报告",
      criteria: ["三段结论齐全"],
      depends_on: ["s1"],
      status: "running",
      attempts: 1,
      verdict: "",
      evidence: [],
      note: "",
    },
    {
      id: "s3",
      title: "复核",
      criteria: [],
      depends_on: ["s2"],
      status: "pending",
      attempts: 0,
      verdict: "",
      evidence: [],
      note: "",
    },
  ],
  tree: {
    id: "root",
    title: "季度报告",
    status: "running",
    depends_on: [],
    criteria: [],
    children: [{id: "n1", title: "写正文", status: "running", depends_on: [], criteria: [], children: []}],
    truncated_depth: false,
    truncated_nodes: false,
    error: "",
  },
  repair_rounds: 1,
  limits: {turns: 3, cost: 0, seconds: 0},
};

it("parses stages, tree and progress out of a plan payload", () => {
  const plan = parsePlan(PLAN);
  expect(plan?.goal).toBe("把季度报告做完");
  expect(plan?.stages).toHaveLength(3);
  expect(plan?.status).toBe("executing");
  expect(plan?.tree?.children[0]?.title).toBe("写正文");
  expect(plan?.repair_rounds).toBe(1);
  const progress = planProgress(plan?.stages ?? []);
  expect(progress.passed).toBe(1);
  expect(progress.total).toBe(3);
  expect(progress.percent).toBe(33);
});

it("treats a malformed payload as no plan instead of crashing", () => {
  expect(parsePlan(null)).toBeNull();
  expect(parsePlan("不是对象")).toBeNull();
  // 阶段不是列表时没有可展示的内容——诚实地说「没有计划」，不要给一个空壳。
  expect(parsePlan({stages: "不是列表"})).toBeNull();
  const plan = parsePlan({stages: [{title: "阶段", status: "不存在的状态"}]});
  expect(plan?.stages[0]?.status).toBe("pending");
});

it("reports the dependencies that are not passed yet", () => {
  const stages = parsePlan(PLAN)?.stages ?? [];
  expect(blockingStages(stages[1], stages)).toEqual([]);
  expect(blockingStages(stages[2], stages)).toEqual(["s2"]);
});

it("renders the plan board from the goal_plan run event", async () => {
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  vi.spyOn(api, "runs").mockResolvedValue({
    items: [{id: "run-1"}],
    total: 1,
    limit: 1,
    offset: 0,
  } as unknown as Awaited<ReturnType<typeof api.runs>>);
  const logs = vi.spyOn(api, "runLogs").mockResolvedValue({
    items: [
      {
        id: "event-1",
        run_id: "run-1",
        seq: 7,
        type: "task.goal_plan",
        created_at: "2026-12-27T00:00:00Z",
        payload: {plan: PLAN},
      },
    ],
    total: 1,
    limit: 1,
    offset: 0,
  } as unknown as Awaited<ReturnType<typeof api.runLogs>>);

  await act(async () => {
    root.render(<PlanBoard conversationId="c1" onError={() => undefined} />);
  });

  expect(logs).toHaveBeenCalledWith({
    runId: "run-1",
    eventType: "task.goal_plan",
    limit: 1,
    offset: 0,
  });
  const text = host.textContent ?? "";
  expect(text).toContain("执行计划");
  expect(text).toContain("收集资料");
  expect(text).toContain("写报告");
  expect(text).toContain("验收通过");
  expect(text).toContain("已通过 1 / 3 个阶段");
  expect(text).toContain("任务树");
  expect(text).toContain("季度报告");

  await act(async () => root.unmount());
});
