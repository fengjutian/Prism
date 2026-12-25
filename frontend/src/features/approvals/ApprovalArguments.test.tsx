import {renderToStaticMarkup} from "react-dom/server";
import {afterEach, expect, it, vi} from "vitest";
import {PreferencesProvider} from "../../preferences/Preferences";
import {ApprovalArguments} from "./ApprovalArguments";

afterEach(() => {
  vi.unstubAllGlobals();
});

it("shows the local directory and complete multiline command only for local shell approvals", () => {
  vi.stubGlobal("matchMedia", () => ({matches: false}));
  const render = (tool: string, mode: string) =>
    renderToStaticMarkup(
      <PreferencesProvider>
        <ApprovalArguments
          item={{
            tool_name: tool,
            arguments: {
              command: "npm run build\necho <ok>",
              _prism_shell: {cwd: "/demo project", mode, revision: "internal-id"},
            },
          }}
        />
      </PreferencesProvider>,
    );
  const html = render("shell.exec", "local");
  expect(html).toContain("/demo project");
  expect(html).toContain("npm run build\necho &lt;ok&gt;");
  expect(html).not.toContain("internal-id");
  expect(render("shell.exec", "native")).toContain("internal-id");
  expect(render("other", "local")).toContain("internal-id");
  const project = renderToStaticMarkup(
    <PreferencesProvider>
      <ApprovalArguments
        item={{
          tool_name: "shell.dev.start",
          arguments: {
            _prism_shell: {
              mode: "local",
              cwd: "/demo",
              command: "npm run dev -- --host 127.0.0.1 --port 53000",
              manifest: "internal-id",
            },
          },
        }}
      />
    </PreferencesProvider>,
  );
  expect(project).toContain("npm run dev -- --host 127.0.0.1 --port 53000");
  expect(project).not.toContain("internal-id");
  for (const tool of [
    "shell.task.start",
    "shell.dev.restart",
    "shell.python.test",
    "shell.rust.build",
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
  ]) {
    const html = renderToStaticMarkup(
      <PreferencesProvider>
        <ApprovalArguments
          item={{
            tool_name: tool,
            arguments: {
              _prism_shell: {
                mode: "local",
                cwd: "/demo",
                command: "npm run test",
                revision: "internal-id",
              },
            },
          }}
        />
      </PreferencesProvider>,
    );
    expect(html).toContain("npm run test");
    expect(html).not.toContain("internal-id");
  }
});
