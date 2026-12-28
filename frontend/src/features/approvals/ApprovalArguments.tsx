import {Alert, Collapsible, CollapsibleContent, CollapsibleTrigger} from "@prism/ui";
import {ArrowDown, FileText, ShieldAlert} from "lucide-react";
import {usePreferences} from "../../preferences/Preferences";
import type {Approval} from "../../types";
import "./approval-review.css";

type ReviewItem = Pick<Approval, "tool_name" | "arguments"> &
  Partial<Pick<Approval, "steps" | "current_step" | "status">>;

function field(value: unknown) {
  return typeof value === "string" && value.trim() ? value : "";
}

export function unsafeMove(item: ReviewItem) {
  return (
    item.tool_name === "local_directory.move" &&
    /\.(vsdx|vsdm|docx|xlsx|pptx|doc|xls|ppt|pdf|zip)$/i.test(field(item.arguments?.path)) &&
    /\.(html?|txt|md|json|xml|csv|js|css|svg)$/i.test(field(item.arguments?.destination))
  );
}

function FilePath({label, path}: {label: string; path: string}) {
  const index = Math.max(path.lastIndexOf("/"), path.lastIndexOf("\\"));
  return (
    <div className="approval-file">
      <FileText size={16} aria-hidden />
      <div>
        <span>{label}</span> <bdi>{path.slice(index + 1)}</bdi>
        <code dir="ltr">{path}</code>
      </div>
    </div>
  );
}

export function ApprovalArguments({item}: {item: ReviewItem}) {
  const {t} = usePreferences();
  const step = item.steps?.[item.current_step ?? 0];
  const purpose = field(item.arguments?.purpose) || field(step && "purpose" in step && step.purpose);
  const task = field(step && "task_context" in step && step.task_context);
  const source = field(item.arguments?.path);
  const target = field(item.arguments?.destination);
  const move = item.tool_name === "local_directory.move" && source && target;
  const folder = (path: string) => path.replaceAll("\\", "/").split("/").slice(0, -1).join("/");
  const ext = (path: string) => /\.[^./\\]+$/.exec(path)?.[0].toLowerCase() ?? "";
  const outbound = ["channel.push", "channel.send", "channel.message"].includes(item.tool_name);
  const desktop = ["computer.click", "computer.type", "computer.key"].includes(item.tool_name);
  const shell = item.tool_name.startsWith("shell.");
  const pending = !item.status || item.status === "pending";
  const danger = unsafeMove(item);
  return (
    <div className="approval-review">
      {move && (
        <strong>{folder(source) === folder(target) ? t("重命名文件") : t("移动文件到其他目录")}</strong>
      )}
      {task && (
        <div>
          <b>{t("关联任务")}</b> <bdi>{task}</bdi>
        </div>
      )}
      <div>
        <b>{t("Agent 说明的用途")}</b> <bdi>{purpose || t("未提供具体理由")}</bdi>
      </div>
      {move ? (
        <div className="approval-paths">
          <FilePath label={t("原路径")} path={source} />
          <ArrowDown aria-hidden size={15} />
          <FilePath label={t("目标路径")} path={target} />
        </div>
      ) : (
        <ArgumentDetails item={item} />
      )}
      <div className="approval-impact">
        <ShieldAlert size={16} aria-hidden />
        <div>
          <b>{t("风险与恢复")}</b>
          <div>
            {move
              ? t(
                  "原路径将失效，已有下载链接可能无法使用。不会覆盖同名文件，也不会自动备份。原位置空闲时可移回。",
                )
              : outbound
                ? t("消息将发送给外部接收者，可能无法撤回。请核对接收者、正文和附件。")
                : desktop
                  ? t("操作会作用于当前桌面，可能触发提交或输入敏感信息。请确认焦点窗口，操作可能无法撤销。")
                  : shell
                    ? t("命令可能修改文件或系统状态。请核对命令、执行目录和备份，系统不保证自动回滚。")
                    : t("请核对工具参数和影响范围。无法确认能否撤销，请先确认有可用的恢复方式。")}
          </div>
          {move && ext(source) !== ext(target) && (
            <strong>{t("扩展名将改变。改名不会转换文件格式，可能导致文件无法打开。")}</strong>
          )}
        </div>
      </div>
      {pending && (
        <div className="approval-advice">
          {danger
            ? t("系统已拦截该改名。请拒绝并要求 Agent 使用文档工具验证原文件。")
            : !purpose
              ? t("建议先拒绝并要求重新规划，补充操作理由后再决定。")
              : t("仅在用途符合任务要求、操作对象和风险均已确认时批准。")}
        </div>
      )}
      {move && (
        <Collapsible>
          <CollapsibleTrigger>{t("查看原始参数")}</CollapsibleTrigger>
          <CollapsibleContent>
            <ArgumentDetails item={item} />
          </CollapsibleContent>
        </Collapsible>
      )}
    </div>
  );
}

function ArgumentDetails({item}: {item: ReviewItem}) {
  const {t} = usePreferences();
  const snapshot = item.arguments?._prism_shell;
  const project = [
    "shell.build",
    "shell.install",
    "shell.dev.start",
    "shell.dev.restart",
    "shell.task.start",
    "shell.python.test",
    "shell.python.deps_check",
    "shell.python.fmt_check",
    "shell.python.collect",
    "shell.python.packages",
    "shell.python.slow_tests",
    "shell.python.pytest",
    "shell.python.build",
    "shell.python.lint",
    "shell.python.typecheck",
    "shell.rust.check",
    "shell.go.build",
    "shell.go.test",
    "shell.maven.validate",
    "shell.maven.compile",
    "shell.maven.test",
    "shell.maven.package",
    "shell.maven.verify",
    "shell.gradle.classes",
    "shell.gradle.test",
    "shell.gradle.build",
    "shell.gradle.tasks",
    "shell.gradle.dependencies",
    "shell.python.coverage",
    "shell.python.last_failed",
    "shell.python.lint_stats",
    "shell.rust.release",
    "shell.rust.features",
    "shell.rust.collect",
    "shell.go.modules",
    "shell.go.verify",
    "shell.go.collect",
    "shell.go.benchmark",
    "shell.go.coverage",
    "shell.go.vet",
    "shell.go.packages",
    "shell.rust.tree",
    "shell.rust.duplicates",
    "shell.rust.all_targets",
    "shell.rust.doc",
    "shell.rust.doctest",
    "shell.rust.build",
    "shell.rust.test",
    "shell.rust.clippy",
    "shell.rust.fmt_check",
    "shell.test",
    "shell.lint",
    "shell.typecheck",
  ].includes(item.tool_name);
  const command =
    project && snapshot && typeof snapshot === "object" && "command" in snapshot
      ? snapshot.command
      : item.arguments?.command;
  if (
    (item.tool_name === "shell.exec" || project) &&
    snapshot &&
    typeof snapshot === "object" &&
    "mode" in snapshot &&
    snapshot.mode === "local" &&
    "cwd" in snapshot &&
    typeof snapshot.cwd === "string" &&
    typeof command === "string"
  ) {
    return (
      <div>
        <Alert
          type="warning"
          message={t("本机命令将以当前账户运行，可访问目录外文件、联网和修改系统设置。")}
        />
        <b>{t("命令启动目录")}</b>
        <pre className="approval-args">{snapshot.cwd}</pre>
        <b>{t("待执行命令")}</b>
        <pre
          className="approval-args"
          style={{maxHeight: "none", whiteSpace: "pre-wrap", overflowWrap: "anywhere"}}
        >
          {command}
        </pre>
      </div>
    );
  }
  return <pre className="approval-args">{JSON.stringify(item.arguments, null, 2)}</pre>;
}
