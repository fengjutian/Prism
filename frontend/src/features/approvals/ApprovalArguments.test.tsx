import {renderToStaticMarkup} from "react-dom/server";
import {afterEach, expect, it, vi} from "vitest";
import {PreferencesProvider} from "../../preferences/Preferences";
import {ApprovalArguments, unsafeMove} from "./ApprovalArguments";

afterEach(() => {
  vi.unstubAllGlobals();
});

it("shows both paths, purpose and consequences without presenting a rename as a copy", () => {
  vi.stubGlobal("matchMedia", () => ({matches: false}));
  const item = {
    tool_name: "local_directory.move",
    arguments: {path: "out/flow.vsdx", destination: "out/审批流程.vsdx", purpose: "整理交付文件"},
  };
  const html = renderToStaticMarkup(
    <PreferencesProvider>
      <ApprovalArguments item={item} />
    </PreferencesProvider>,
  );
  expect(html).toContain("整理交付文件");
  expect(html).toContain("重命名文件");
  expect(html).toContain("out/flow.vsdx");
  expect(html).toContain("out/审批流程.vsdx");
  expect(html).toContain("不会自动备份");
  expect(unsafeMove(item)).toBe(false);
});

it("flags a pending binary to HTML rename and does not invent a purpose", () => {
  vi.stubGlobal("matchMedia", () => ({matches: false}));
  const item = {
    tool_name: "local_directory.move",
    arguments: {path: "a/flow.VSDX", destination: "b/probe_copy.HTM"},
  };
  const html = renderToStaticMarkup(
    <PreferencesProvider>
      <ApprovalArguments item={item} />
    </PreferencesProvider>,
  );
  expect(html).toContain("未提供具体理由");
  expect(html).toContain("移动文件到其他目录");
  expect(html).toContain("改名不会转换文件格式");
  expect(html).toContain("系统已拦截该改名");
  expect(unsafeMove(item)).toBe(true);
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
