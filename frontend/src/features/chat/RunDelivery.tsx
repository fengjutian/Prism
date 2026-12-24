import {Button, Disclosure, DisclosureSummary, downloadText, Popconfirm, Progress} from "@prism/ui";
import {splitDiff} from "./splitDiff";
import {useEffect, useState} from "react";
import {request} from "../../api";
import type {Run, RunEvent, ToolInvocation} from "../../types";

type FileChange = {path: string; diff: string; conflict: boolean; rewound: boolean; reason: string | null};
type Resources = {
  calls: number;
  tokens: number | null;
  cost: number | null;
  currency: string | null;
  limits: Record<string, number>;
};
const reasons: Record<string, string> = {
  interaction_pending: "未完成配置的交互验收",
  placeholder: "疑似空实现或占位代码",
  entry: "未在扫描范围内找到组件入口",
  api: "未在扫描范围内匹配到后端路由",
  button: "未发现按钮事件或表单绑定",
  dependency: "找不到依赖",
  syntax: "语法错误",
  type: "类型错误",
  port: "端口已被占用",
  permission: "权限不足",
  assertion: "断言未通过",
  evidence_gap: "执行证据不足或复测尚未通过",
  unfinished_steps: "待办或检查尚未通过",
  unverified_artifacts: "存在未验证产物",
  scope_drift: "写入可能偏离用户限制",
  project_check: "项目检查未通过",
  missing_test_evidence: "缺少测试证据",
  missing_replica_evidence: "网站交付证据不完整，请核对文件写入、页面运行和视觉对比记录",
  criteria_gap: "验收标准未全部满足",
  review_gap: "独立复核存在未完成项",
  tool_failure: "工具失败待核实",
  authorization: "需要授权或审批，请核对被拒操作",
  budget: "预算不足，请检查会话上限",
  environment: "依赖、执行环境或资源不可用",
  transient: "网络或服务异常，重试前请确认原操作状态",
  validation: "检查失败，请核对参数及退出码",
  unknown: "检查工具返回值及运行轨迹",
};
function supplementLabel(event: RunEvent) {
  const p = event.payload;
  if (event.type === "task.supplement_stopped") {
    const reason =
      p.reason === "limit"
        ? "已达到次数上限"
        : p.reason === "no_progress"
          ? "未完成项没有减少"
          : "请查看执行轨迹";
    return (
      "已停止自动补跑 · " +
      reason +
      (typeof p.remaining === "number" ? " · 当时剩余 " + p.remaining + " 项" : "")
    );
  }
  const title = typeof p.attempt === "number" ? "第 " + p.attempt + " 次自动补跑" : "补充步骤";
  return title + " · " + (Array.isArray(p.steps) && p.steps.length ? p.steps.join("、") : "复查遗漏");
}

export function deliverySummary(run: Run, events: RunEvent[], calls: ToolInvocation[]) {
  const latest = (kind: string) => events.filter((e) => e.type === kind).at(-1)?.payload;
  const final = latest("task.delivery");
  const pre = latest("task.preflight");
  const issues = Array.isArray(final?.reasons)
    ? final.reasons.map((r) => reasons[String(r)] ?? String(r))
    : [];
  const verdict =
    run.status === "running"
      ? "进行中"
      : run.status !== "succeeded"
        ? "运行未成功"
        : final?.status === "verified"
          ? "已有检查通过，待核对交付范围"
          : final?.status === "incomplete"
            ? "未完成"
            : "证据不足，需人工确认";
  const lines = ["验收结论 · " + verdict, ...issues];
  const audit = latest("feature.audit");
  if (audit && Array.isArray(audit.issues)) {
    lines.push(
      "静态检查 · " + audit.files + " 个已读写文件，" + audit.issues.length + " 项待核实（仅供排查）",
    );
    for (const item of audit.issues)
      lines.push(
        (reasons[item.kind] ?? item.kind) +
          " · " +
          item.path +
          (item.line ? " 第 " + item.line + " 行" : "") +
          (item.endpoint ? " · " + item.endpoint : ""),
      );
  }
  const flow = latest("feature.flow");
  if (flow && Array.isArray(flow.checks)) {
    lines.push("本地交互验收 · " + (flow.passed ? "通过" : "未通过"));
    for (const step of flow.checks)
      lines.push("步骤 " + step.step + " · " + (step.passed ? "通过" : "未通过"));
  }
  if (latest("model.extended")) lines.push("模型输出截断后已续写");
  if (latest("tool.arguments_normalized")) lines.push("已按工具参数类型校正输入");
  const criteria = latest("task.acceptance")?.criteria;
  const scope = latest("project.scope");
  if (Array.isArray(scope?.stack)) lines.push("技术栈 · " + (scope.stack.join(" / ") || "未识别"));
  if (Array.isArray(scope?.paths) && scope.paths.length) lines.push("可能受影响 · " + scope.paths.join("、"));
  const coverage = latest("task.coverage");
  if (coverage && Number(coverage.total) > 0)
    lines.push(
      "需求覆盖 · " +
        coverage.covered +
        "/" +
        coverage.total +
        " · " +
        Math.round((Number(coverage.covered) * 100) / Number(coverage.total)) +
        "%",
    );
  for (const [kind, label] of [
    ["project.test_written", "已写入单元测试"],
    ["task.stalled", "检测到重复结果，已要求调整策略"],
    ["run.recovered", "已从断点恢复"],
    ["task.checkpoint", "已记录安全断点"],
    ["model.rate_limit", "模型限流，已等待重试"],
  ]) {
    if (latest(kind)) lines.push(label);
  }
  if (Array.isArray(criteria)) for (const item of criteria) lines.push("验收标准 · " + item);
  const review = latest("task.independent_review");
  if (review) {
    lines.push(
      "独立复核 · " + (review.continued ? "继续补做" : review.verdict === "pass" ? "通过" : "待核实"),
    );
    if (Array.isArray(review.missing)) for (const gap of review.missing) lines.push("缺漏 · " + gap);
  }
  const saved = latest("context.continued")?.saved_chars;
  if (saved) lines.push("上下文接续 · 最近精简 " + saved + " 字符");
  if (pre)
    lines.push(
      "执行前工具检查 · 读取 " +
        (pre.read ? "可用" : "未提供") +
        " · 写入 " +
        (pre.write ? "可用" : "未提供") +
        (pre.script ? " · " + pre.script + (pre.script_available ? " 可用" : " 不可用") : ""),
    );
  if (final)
    lines.push(
      "写入 " +
        final.writes +
        " 次 · 检查 " +
        final.checks +
        " 次 · 修复提示 " +
        final.repairs +
        " 次 · 待办 " +
        final.pending +
        " 项",
    );
  const evidence = events.flatMap((e) => {
    const p = e.payload;
    switch (e.type) {
      case "task.handoff":
        return [
          "第 " +
            p.iteration +
            " 轮交接 · 剩余 " +
            p.remaining +
            " 步 · 写入 " +
            p.writes +
            " 次" +
            (p.visual ? " · 视觉复测待完成" : "") +
            (Array.isArray(p.children) && p.children.length
              ? " · 未完成子任务 " + p.children.map((i) => Number(i) + 1).join("、")
              : ""),
        ];
      case "task.root_cause":
        return [
          "故障分析 · " +
            p.tool +
            " · " +
            (reasons[String(p.category)] ?? p.category) +
            " " +
            (p.location || "") +
            " · 第 " +
            p.count +
            " 次失败",
        ];
      case "task.model_changed":
        return ["运行模型已切换 · " + p.model];
      case "task.goal_changed":
        return ["最终目标已更新"];
      case "task.evidence_gap":
        return ["已拦截缺少证据的完成声明"];
      case "task.fix_verified":
        return ["原命令复测通过 · " + p.tool];
      case "task.visual_verified":
        return ["视觉比较通过 · " + p.tool];
      case "task.project_check":
        return [
          "#" + e.seq + " npm run " + p.script + " · " + p.status + " · 退出码 " + (p.exit_code ?? "未知"),
        ];
      case "task.validation":
        return ["#" + e.seq + " " + p.tool + " · " + (p.passed ? "通过" : "未通过")];
      case "artifact.validation":
        return ["#" + e.seq + " 产物 " + (p.artifact_id ?? "") + " · " + p.status];
      case "task.diagnosis":
        return [
          "#" +
            e.seq +
            " " +
            p.tool +
            " · " +
            (reasons[String(p.category)] ?? "待检查") +
            (Array.isArray(p.alternatives) && p.alternatives.length
              ? " · 可选 " + p.alternatives.join("、")
              : ""),
        ];
      case "task.supplement":
      case "task.supplement_stopped":
        return ["#" + e.seq + " " + supplementLabel(e)];
      case "task.drift":
        return [
          "#" +
            e.seq +
            " 目标偏移预警 · " +
            (p.reason === "write_despite_restriction"
              ? "检测到限制写入的要求与实际操作冲突"
              : "请核对原始需求"),
        ];
      default:
        return [];
    }
  });
  for (const call of calls.filter((c) => ["failed", "denied", "error"].includes(c.status)))
    evidence.push(call.tool_name + " · " + (call.error_code || call.status));
  if (run.error_code) lines.push("异常 · " + run.error_code);
  return [...lines, ...evidence];
}

export function RunDelivery({
  run,
  events,
  calls,
  truncated,
}: {
  run: Run;
  events: RunEvent[];
  calls: ToolInvocation[];
  truncated: boolean;
}) {
  const [files, setFiles] = useState<FileChange[]>();
  const [canUndo, allowUndo] = useState(false);
  const [rolling, rewinding] = useState(false);
  const [parallel, compare] = useState(true);
  const [note, report] = useState("");
  const [stats, setStats] = useState<Resources>();
  const [error, fail] = useState("");
  const path = "/runs/" + encodeURIComponent(run.id);
  useEffect(() => {
    let valid = true;
    async function update() {
      try {
        const result = await request<Resources>(path + "/resources");
        if (valid) {
          setStats(result);
          fail("");
        }
      } catch (e) {
        if (valid) fail(String(e));
      }
    }
    void update();
    const timer = run.status === "running" ? setInterval(() => void update(), 5000) : undefined;
    return () => {
      valid = false;
      clearInterval(timer);
    };
  }, [path, run.status]);
  async function changes() {
    allowUndo(false);
    report("正在读取检查点…");
    setFiles(undefined);
    try {
      const result = await request<{files: FileChange[]; reason: string | null; can_rewind: boolean}>(
        path + "/file-checkpoints",
      );
      allowUndo(result.can_rewind === true);
      setFiles(result.files);
      report(result.reason ?? (result.files.length ? "" : "没有本地文件检查点"));
    } catch (e) {
      report(String(e));
    }
  }
  const summary = deliverySummary(run, events, calls);
  const goal = events.filter((e) => e.type === "task.goal_changed").at(-1);
  const lastPlan = calls
    .filter((c) => c.tool_name === "write_todos" && c.status === "succeeded")
    .filter((c) => !goal || Date.parse(c.started_at) >= Date.parse(goal.created_at))
    .sort((a, b) => b.started_at.localeCompare(a.started_at))[0];
  const todos = (lastPlan?.result as {todos?: unknown})?.todos;
  const occurrences = new Map<string, number>();
  const steps = (Array.isArray(todos) ? todos : [])
    .filter((s) => typeof s?.content === "string")
    .map((step) => {
      const count = (occurrences.get(step.content) ?? 0) + 1;
      occurrences.set(step.content, count);
      return {content: String(step.content), status: String(step.status), key: `${step.content}-${count}`};
    });
  const completed = steps.filter((s) => s.status === "completed").length;
  const current = steps.find((s) => s.status === "in_progress");
  const recent = events
    .filter((e) => ["task.supplement", "task.supplement_stopped", "task.goal_changed"].includes(e.type))
    .at(-1);
  const handover = [
    "# 工作交接",
    run.id + " · " + run.status,
    "## 执行计划",
    ...steps.map((s) => "- [" + (s.status === "completed" ? "x" : " ") + "] " + s.content),
    "## 验证与待处理项",
    ...summary,
    "## 运行记录",
    ...calls.map((c) => "- " + c.tool_name + " · " + c.status),
    truncated ? "记录不完整，请核对运行历史。" : "",
  ].join("\n\n");
  const groups = new Map<string, ToolInvocation[]>();
  for (const call of calls) {
    const name = call.tool_name.split(".")[0];
    const group = groups.get(name) ?? [];
    group.push(call);
    groups.set(name, group);
  }
  const elapsed = Math.max(
    0,
    Math.floor((Date.parse(run.finished_at ?? "") || Date.now()) / 1000 - Date.parse(run.started_at) / 1000),
  );
  const metrics = [
    elapsed + " 秒",
    run.iterations + " 轮",
    (stats?.calls ?? run.tool_calls) + " 次工具调用",
    stats?.tokens != null ? stats.tokens + " Token" : "Token 暂无统计",
    stats?.cost != null ? (stats.cost / 1e6).toFixed(6) + " " + stats.currency : "费用待结算或未定价",
  ];
  const limits = stats?.limits;
  const text = [
    "# 交付报告",
    run.id + " · " + run.status + " · " + (run.model ?? ""),
    metrics.join(" · "),
    truncated ? "部分轨迹，记录不完整" : "",
    ...summary,
    ...(files ?? []).map((f) => "文件 · " + f.path + (f.conflict ? "（冲突）" : "")),
  ]
    .filter(Boolean)
    .join("\n\n");
  return (
    <section className="chat-tools-row">
      <strong>{summary[0]}</strong>
      {steps.length > 0 && (
        <div>
          <small>
            {truncated ? "已载入的待办" : "待办进度"} · 已完成 {completed}/{steps.length}
          </small>
          <Progress size="small" percent={(completed * 100) / steps.length} showInfo={false} />
          {current && run.status === "running" && <p>正在处理 · {current.content}</p>}
          <Disclosure>
            <DisclosureSummary>查看待办（剩余 {steps.length - completed} 项）</DisclosureSummary>
            {steps.map((step) => (
              <p key={step.key}>
                {step.status === "completed" ? "已完成" : step.status === "in_progress" ? "已开始" : "待处理"}{" "}
                · {step.content}
              </p>
            ))}
          </Disclosure>
        </div>
      )}
      {recent && recent.type !== "task.goal_changed" && (
        <small role="status">
          {truncated ? "部分记录 · " : ""}
          {supplementLabel(recent)}
        </small>
      )}
      <div className="run-resources">
        {metrics.map((m) => (
          <small key={m}>{m}</small>
        ))}
      </div>
      {limits && (
        <small>
          会话上限 · {limits.seconds || "默认"} 秒 / {limits.turns || "默认"} 轮 / {limits.calls || "默认"}{" "}
          次工具调用
        </small>
      )}
      {error && <small role="alert">{error}</small>}
      {!!calls.length && (
        <Disclosure>
          <DisclosureSummary>执行过程（{calls.length}）</DisclosureSummary>
          {Array.from(groups, ([name, items]) => (
            <Disclosure key={name}>
              <DisclosureSummary>
                {name} · {items.length} 次
              </DisclosureSummary>
              {items.map((item) => (
                <p key={item.id}>
                  {item.tool_name} · {item.status} · {item.started_at} {item.error_code}
                </p>
              ))}
            </Disclosure>
          ))}
        </Disclosure>
      )}
      <Disclosure>
        <DisclosureSummary>验收证据与异常诊断（{summary.length - 1}）</DisclosureSummary>
        {summary.slice(1).map((line, i) => (
          <p key={i}>{line}</p>
        ))}
      </Disclosure>
      <div className="chat-tools-nav">
        <Button size="small" onClick={() => void changes()}>
          查看文件修改与差异
        </Button>
        <Button
          size="small"
          onClick={() => downloadText(text, "delivery-" + run.id + ".md", "text/markdown;charset=utf-8")}
        >
          导出交付报告
        </Button>
        <Button
          size="small"
          onClick={() => downloadText(handover, "handoff-" + run.id + ".md", "text/markdown;charset=utf-8")}
        >
          导出交接文档
        </Button>
      </div>
      <small>文件审查仅覆盖有检查点的授权目录写入。导出报告包含已加载的文件名，不含源码。</small>
      {note && <small role="status">{note}</small>}
      {!!files?.length && (
        <div className="chat-tools-nav">
          <Button size="small" onClick={() => compare(!parallel)}>
            {parallel ? "统一差异" : "并排对比"}
          </Button>
          {canUndo && (
            <Popconfirm
              title="撤销本轮全部有检查点的文件写入？本轮新建的文件将删除。"
              onConfirm={async () => {
                if (rolling) return;
                rewinding(true);
                try {
                  const result = await request<{paths: string[]}>(path + "/file-checkpoints/rewind", {
                    method: "POST",
                  });
                  await changes();
                  report("已撤销 " + result.paths.length + " 个文件的修改");
                } catch (e) {
                  allowUndo(false);
                  report(String(e));
                } finally {
                  rewinding(false);
                }
              }}
            >
              <Button size="small" danger disabled={rolling}>
                撤销本轮文件修改
              </Button>
            </Popconfirm>
          )}
        </div>
      )}
      {files?.map((f) => (
        <Disclosure key={f.path}>
          <DisclosureSummary>
            {f.path} ·{" "}
            {f.rewound
              ? "已回滚"
              : f.conflict
                ? "冲突"
                : f.diff.startsWith("--- /dev/null")
                  ? "新增"
                  : "修改"}
          </DisclosureSummary>
          {f.reason && <small>{f.reason}</small>}
          {parallel ? (
            <div className="split-review">
              <strong>修改前</strong>
              <strong>修改后</strong>
              {splitDiff(f.diff).flatMap((r, i) => [
                <pre key={"l" + i} className={r.kind === "change" ? "removed" : ""}>
                  {r.left || " "}
                </pre>,
                <pre key={"r" + i} className={r.kind === "change" ? "added" : ""}>
                  {r.right || " "}
                </pre>,
              ])}
            </div>
          ) : (
            <pre className="run-diff">
              {f.diff.split("\n").map((line, i) => (
                <span
                  key={i}
                  className={
                    line.startsWith("@@")
                      ? "hunk"
                      : i < 2
                        ? ""
                        : line.startsWith("+")
                          ? "added"
                          : line.startsWith("-")
                            ? "removed"
                            : ""
                  }
                >
                  {line || " "}
                </span>
              ))}
            </pre>
          )}
        </Disclosure>
      ))}
    </section>
  );
}
