import {afterEach, beforeEach, describe, expect, it, vi} from "vitest";
import {act} from "react";
import {createRoot} from "react-dom/client";
import type {Root} from "react-dom/client";

type CatalogPayload = {
  commands: {name: string; description: string}[];
  allowed_commands: string[];
  max_timeout_seconds: number;
  max_command_chars: number;
  sessions_enabled: boolean;
  backend: "executor" | "host";
};

const DEFAULT_CATALOG: CatalogPayload = {
  commands: [{name: "ls", description: "列出文件"}],
  allowed_commands: ["ls", "cat"],
  max_timeout_seconds: 10,
  max_command_chars: 500,
  sessions_enabled: true,
  backend: "executor",
};

const mocks = vi.hoisted(() => ({
  terminalCommands: vi.fn(
    async (): Promise<CatalogPayload> => ({
      commands: [{name: "ls", description: "列出文件"}],
      allowed_commands: ["ls", "cat"],
      max_timeout_seconds: 10,
      max_command_chars: 500,
      sessions_enabled: true,
      backend: "executor",
    }),
  ),
  terminalExec: vi.fn(async () => ({
    command: "ls",
    status: "succeeded",
    exit_code: 0,
    stdout: "file1\n",
    stderr: "",
    stdout_truncated: false,
    stderr_truncated: false,
    duration_ms: 3,
    image: "img",
  })),
  terminalExecStream: vi.fn(
    async (
      _command: string,
      _timeoutSeconds: number | null,
      handlers?: {onLog?: (stream: string, text: string) => void},
      _signal?: AbortSignal,
    ) => {
      handlers?.onLog?.("stdout", "file1\n");
      return {
        command: "ls",
        status: "succeeded",
        exit_code: 0,
        stdout: "file1\n",
        stderr: "",
        stdout_truncated: false,
        stderr_truncated: false,
        duration_ms: 3,
        image: "img",
      };
    },
  ),
  terminalCreateSession: vi.fn(async () => ({
    id: "term_1",
    created_at: 1000,
    last_active_at: 1000,
    expires_at: 2000,
    idle_expires_at: 2000,
    cwd: "",
    commands: 0,
    workspace_bytes: 0,
    status: "active",
  })),
  terminalSessions: vi.fn(async () => ({sessions: []})),
  terminalSession: vi.fn(async () => ({
    id: "term_1",
    created_at: 1000,
    last_active_at: 1000,
    expires_at: 2000,
    idle_expires_at: 2000,
    cwd: "",
    commands: 1,
    workspace_bytes: 0,
    status: "active",
    history: [
      {
        command: "ls",
        cwd: "",
        status: "succeeded",
        exit_code: 0,
        stdout: "file1\n",
        stderr: "",
        duration_ms: 4,
        at: 1000,
      },
    ],
  })),
  terminalSessionExec: vi.fn(async () => ({
    session_id: "term_1",
    command: "ls",
    cwd: "",
    status: "succeeded",
    exit_code: 0,
    stdout: "file1\n",
    stderr: "",
    stdout_truncated: false,
    stderr_truncated: false,
    duration_ms: 4,
    image: "img",
  })),
  terminalSessionExecStream: vi.fn(
    async (
      _sessionId: string,
      _command: string,
      _timeoutSeconds: number | null,
      handlers?: {onLog?: (stream: string, text: string) => void},
      _signal?: AbortSignal,
    ) => {
      handlers?.onLog?.("stdout", "file1\n");
      return {
        session_id: "term_1",
        command: "ls",
        cwd: "",
        status: "succeeded",
        exit_code: 0,
        stdout: "file1\n",
        stderr: "",
        stdout_truncated: false,
        stderr_truncated: false,
        duration_ms: 4,
        image: "img",
      };
    },
  ),
  terminalCloseSession: vi.fn(async () => undefined),
  terminalSessionFiles: vi.fn(async () => ({
    session_id: "term_1",
    files: [] as {path: string; size: number; is_dir: boolean}[],
  })),
}));

vi.mock("../../../api", () => ({
  ApiError: class extends Error {
    status = 0;
    failure = "";
  },
  api: {
    terminalCommands: mocks.terminalCommands,
    terminalExec: mocks.terminalExec,
    terminalCreateSession: mocks.terminalCreateSession,
    terminalSessions: mocks.terminalSessions,
    terminalSession: mocks.terminalSession,
    terminalSessionExec: mocks.terminalSessionExec,
    terminalCloseSession: mocks.terminalCloseSession,
    terminalSessionFiles: mocks.terminalSessionFiles,
  },
  terminalExecStream: mocks.terminalExecStream,
  terminalSessionExecStream: mocks.terminalSessionExecStream,
  readCsrfToken: () => "",
  tokenStore: {get: () => "", set: () => undefined},
}));

import {PreferencesProvider} from "../../../preferences/Preferences";
import {useAuth} from "../../../stores/auth";
import {TerminalPage} from "./TerminalPage";

const roots: Root[] = [];

async function render(): Promise<HTMLElement> {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  roots.push(root);
  await act(async () => {
    root.render(
      <PreferencesProvider>
        <TerminalPage />
      </PreferencesProvider>,
    );
  });
  return container;
}

function typeInto(input: HTMLInputElement, text: string) {
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
  setter?.call(input, text);
  input.dispatchEvent(new Event("input", {bubbles: true}));
}

beforeEach(() => {
  (globalThis as {IS_REACT_ACT_ENVIRONMENT?: boolean}).IS_REACT_ACT_ENVIRONMENT = true;
  localStorage.clear();
  localStorage.setItem("agent-platform.theme", "light");
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }));
  for (const fn of Object.values(mocks)) fn.mockClear();
  mocks.terminalCommands.mockResolvedValue(DEFAULT_CATALOG);
  mocks.terminalSessions.mockResolvedValue({sessions: []});
  mocks.terminalSessionFiles.mockResolvedValue({session_id: "term_1", files: []});
  useAuth.setState({
    token: "",
    me: {key_id: "key", name: "Tester", role: "admin", permissions: ["write:agents"]},
  });
});

afterEach(() => {
  for (const root of roots.splice(0)) act(() => root.unmount());
  document.body.innerHTML = "";
});

describe("执行后端提示", () => {
  it("宿主直跑时显示常驻的非隔离提示", async () => {
    mocks.terminalCommands.mockResolvedValue({...DEFAULT_CATALOG, backend: "host"});
    const container = await render();
    const banner = container.querySelector(".terminal-host-mode");
    expect(banner).not.toBeNull();
    expect(banner?.textContent).toContain("非隔离");
  });

  it("容器执行器模式不显示该提示", async () => {
    const container = await render();
    expect(container.querySelector(".terminal-host-mode")).toBeNull();
  });
});

describe("终端会话", () => {
  it("服务端说会话没开时，不给切会话", async () => {
    mocks.terminalCommands.mockResolvedValue({
      commands: [],
      allowed_commands: [],
      max_timeout_seconds: 10,
      max_command_chars: 500,
      sessions_enabled: false,
      backend: "executor",
    });
    const container = await render();
    const modes = container.querySelectorAll<HTMLButtonElement>(".terminal-mode button");
    expect(modes).toHaveLength(2);
    expect(modes[1].disabled).toBe(true);
  });

  it("切到会话模式后，命令走会话接口而不是单次接口", async () => {
    const container = await render();
    const modes = container.querySelectorAll<HTMLButtonElement>(".terminal-mode button");
    expect(modes[1].disabled).toBe(false);

    await act(async () => {
      modes[1].click();
    });

    const input = container.querySelector(".terminal-input input") as HTMLInputElement;
    await act(async () => {
      typeInto(input, "ls");
    });
    await act(async () => {
      input.dispatchEvent(new KeyboardEvent("keydown", {key: "Enter", bubbles: true, cancelable: true}));
      await new Promise((resolve) => setTimeout(resolve, 0));
    });

    expect(mocks.terminalCreateSession).toHaveBeenCalled();
    expect(mocks.terminalSessionExecStream).toHaveBeenCalledWith(
      "term_1",
      "ls",
      5,
      expect.any(Object),
      expect.any(AbortSignal),
    );
    expect(mocks.terminalExecStream).not.toHaveBeenCalled();
  });

  it("单次模式仍然走单次接口", async () => {
    const container = await render();
    const input = container.querySelector(".terminal-input input") as HTMLInputElement;
    await act(async () => {
      typeInto(input, "ls");
    });
    await act(async () => {
      input.dispatchEvent(new KeyboardEvent("keydown", {key: "Enter", bubbles: true, cancelable: true}));
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
    expect(mocks.terminalExecStream).toHaveBeenCalledWith(
      "ls",
      5,
      expect.any(Object),
      expect.any(AbortSignal),
    );
    expect(mocks.terminalSessionExecStream).not.toHaveBeenCalled();
  });

  it("点击命令胶囊会填入命令并聚焦输入框", async () => {
    const container = await render();
    const chip = container.querySelector(".terminal-chip") as HTMLButtonElement;
    const input = container.querySelector(".terminal-input input") as HTMLInputElement;
    await act(async () => {
      chip.click();
    });
    expect(input.value).toBe("ls ");
    expect(document.activeElement).toBe(input);
  });

  it("清空日志不会丢掉命令历史", async () => {
    const container = await render();
    const input = container.querySelector(".terminal-input input") as HTMLInputElement;
    await act(async () => {
      typeInto(input, "ls");
    });
    await act(async () => {
      input.dispatchEvent(new KeyboardEvent("keydown", {key: "Enter", bubbles: true, cancelable: true}));
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
    expect(container.querySelectorAll(".terminal-entry")).toHaveLength(1);

    const clear = Array.from(container.querySelectorAll<HTMLButtonElement>("button")).find((button) =>
      button.textContent?.includes("清空"),
    );
    await act(async () => {
      clear?.click();
    });
    expect(container.querySelectorAll(".terminal-entry")).toHaveLength(0);
    expect(container.querySelector(".terminal-empty")).not.toBeNull();

    await act(async () => {
      input.dispatchEvent(new KeyboardEvent("keydown", {key: "ArrowUp", bubbles: true, cancelable: true}));
    });
    expect(input.value).toBe("ls");
  });

  it("会话历史会从服务端恢复", async () => {
    const container = await render();
    const modes = container.querySelectorAll<HTMLButtonElement>(".terminal-mode button");
    await act(async () => {
      modes[1].click();
    });
    const input = container.querySelector(".terminal-input input") as HTMLInputElement;
    await act(async () => {
      typeInto(input, "ls");
    });
    await act(async () => {
      input.dispatchEvent(new KeyboardEvent("keydown", {key: "Enter", bubbles: true, cancelable: true}));
      await new Promise((resolve) => setTimeout(resolve, 0));
    });

    await act(async () => {
      modes[0].click();
    });
    expect(container.querySelectorAll(".terminal-entry")).toHaveLength(0);

    await act(async () => {
      modes[1].click();
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
    expect(mocks.terminalSession).toHaveBeenCalledWith("term_1");
    expect(container.querySelectorAll(".terminal-entry")).toHaveLength(1);
    expect(container.textContent).toContain("file1");
  });

  it("会话模式可以查看会话文件", async () => {
    mocks.terminalSessionFiles.mockResolvedValue({
      session_id: "term_1",
      files: [{path: "output/result.txt", size: 12, is_dir: false}],
    });
    const container = await render();
    const modes = container.querySelectorAll<HTMLButtonElement>(".terminal-mode button");
    await act(async () => {
      modes[1].click();
    });
    const input = container.querySelector(".terminal-input input") as HTMLInputElement;
    await act(async () => {
      typeInto(input, "ls");
    });
    await act(async () => {
      input.dispatchEvent(new KeyboardEvent("keydown", {key: "Enter", bubbles: true, cancelable: true}));
      await new Promise((resolve) => setTimeout(resolve, 0));
    });

    const fileButton = Array.from(container.querySelectorAll<HTMLButtonElement>("button")).find(
      (button) => button.textContent?.trim() === "文件",
    );
    await act(async () => {
      fileButton?.click();
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
    expect(mocks.terminalSessionFiles).toHaveBeenCalledWith("term_1");
    expect(document.body.textContent).toContain("output/result.txt");
  });
});

describe("补齐能力", () => {
  it("只读角色不能执行命令", async () => {
    useAuth.setState({
      token: "",
      me: {key_id: "key", name: "Tester", role: "viewer", permissions: []},
    });
    const container = await render();
    const input = container.querySelector(".terminal-input input") as HTMLInputElement;
    expect(input.disabled).toBe(true);
    expect(container.textContent).toContain("只读");
  });

  it("Tab 会补全命令名", async () => {
    const container = await render();
    const input = container.querySelector(".terminal-input input") as HTMLInputElement;
    await act(async () => {
      typeInto(input, "l");
    });
    await act(async () => {
      input.dispatchEvent(new KeyboardEvent("keydown", {key: "Tab", bubbles: true, cancelable: true}));
    });
    expect(input.value).toBe("ls ");
  });

  it("历史命令可以一键重跑", async () => {
    const container = await render();
    const input = container.querySelector(".terminal-input input") as HTMLInputElement;
    await act(async () => {
      typeInto(input, "ls");
    });
    await act(async () => {
      input.dispatchEvent(new KeyboardEvent("keydown", {key: "Enter", bubbles: true, cancelable: true}));
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
    const rerun = Array.from(container.querySelectorAll<HTMLButtonElement>("button")).find(
      (button) => button.textContent?.trim() === "重跑",
    );
    await act(async () => {
      rerun?.click();
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
    expect(mocks.terminalExecStream).toHaveBeenCalledTimes(2);
  });

  it("会话模式会展示 cd 命令", async () => {
    const container = await render();
    const modes = container.querySelectorAll<HTMLButtonElement>(".terminal-mode button");
    await act(async () => {
      modes[1].click();
    });
    expect(
      Array.from(container.querySelectorAll(".terminal-chip")).some(
        (chip) => chip.textContent?.trim() === "cd",
      ),
    ).toBe(true);
  });

  it("运行中的命令可以停止并显示已取消", async () => {
    mocks.terminalExecStream.mockImplementationOnce(
      (_command, _timeoutSeconds, _handlers, signal) =>
        new Promise<never>((_resolve, reject) => {
          signal?.addEventListener("abort", () => reject(new Error("aborted")));
        }),
    );
    const container = await render();
    const input = container.querySelector(".terminal-input input") as HTMLInputElement;
    await act(async () => {
      typeInto(input, "ls");
    });
    await act(async () => {
      input.dispatchEvent(new KeyboardEvent("keydown", {key: "Enter", bubbles: true, cancelable: true}));
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
    expect(container.textContent).toContain("执行中");

    const stop = Array.from(container.querySelectorAll<HTMLButtonElement>("button")).find(
      (button) => button.textContent?.trim() === "停止",
    );
    await act(async () => {
      stop?.click();
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
    expect(container.textContent).toContain("已取消");
  });

  it("流式日志按行补换行展示", async () => {
    let finish: (() => void) | undefined;
    mocks.terminalExecStream.mockImplementationOnce((_command, _timeoutSeconds, handlers) => {
      handlers?.onLog?.("stdout", "line1");
      handlers?.onLog?.("stdout", "line2");
      return new Promise((resolve) => {
        finish = () =>
          resolve({
            command: "ls",
            status: "succeeded",
            exit_code: 0,
            stdout: "line1\nline2\n",
            stderr: "",
            stdout_truncated: false,
            stderr_truncated: false,
            duration_ms: 3,
            image: "img",
          });
      });
    });
    const container = await render();
    const input = container.querySelector(".terminal-input input") as HTMLInputElement;
    await act(async () => {
      typeInto(input, "ls");
    });
    await act(async () => {
      input.dispatchEvent(new KeyboardEvent("keydown", {key: "Enter", bubbles: true, cancelable: true}));
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
    expect(container.querySelector(".terminal-out")?.textContent).toBe("line1\nline2\n");
    await act(async () => {
      finish?.();
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
  });

  it("命令历史会写入本地存储", async () => {
    const first = await render();
    const input = first.querySelector(".terminal-input input") as HTMLInputElement;
    await act(async () => {
      typeInto(input, "ls");
    });
    await act(async () => {
      input.dispatchEvent(new KeyboardEvent("keydown", {key: "Enter", bubbles: true, cancelable: true}));
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
    expect(localStorage.getItem("prism.terminal.history")).toContain("ls");

    const second = await render();
    const nextInput = second.querySelector(".terminal-input input") as HTMLInputElement;
    await act(async () => {
      nextInput.dispatchEvent(
        new KeyboardEvent("keydown", {key: "ArrowUp", bubbles: true, cancelable: true}),
      );
    });
    expect(nextInput.value).toBe("ls");
  });
});
