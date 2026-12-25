import {Alert} from "@prism/ui";
import {usePreferences} from "../../preferences/Preferences";
import type {Approval} from "../../types";

export function ApprovalArguments({item}: {item: Pick<Approval, "tool_name" | "arguments">}) {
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
