import {afterEach, beforeEach, describe, expect, it, vi} from "vitest";
import {act} from "react";
import {createRoot} from "react-dom/client";
import type {Root} from "react-dom/client";
import {MemoryRouter} from "react-router-dom";

const mocks = vi.hoisted(() => ({
  gitRoots: vi.fn(async () => ({
    enabled: true,
    total: 2,
    roots: [
      {
        id: "team-repo",
        name: "team-repo",
        path: "D:/github/team-repo",
        is_repo: true,
        source: "env" as const,
      },
      {
        id: "sandbox",
        name: "sandbox",
        path: "D:/github/sandbox",
        is_repo: false,
        source: "ui" as const,
      },
    ],
  })),
  setGitRoots: vi.fn(async () => ({
    enabled: true,
    total: 1,
    roots: [
      {
        id: "team-repo",
        name: "team-repo",
        path: "D:/github/team-repo",
        is_repo: true,
        source: "env" as const,
      },
    ],
  })),
}));

vi.mock("../../api", () => ({
  ApiError: class extends Error {
    status = 0;
  },
  api: {gitRoots: mocks.gitRoots, setGitRoots: mocks.setGitRoots},
  readCsrfToken: () => "",
  tokenStore: {get: () => "", set: () => undefined},
}));

let ME: {platform_admin: boolean} | null = null;
vi.mock("../../stores/auth", () => ({
  useAuth: (selector: (state: {me: typeof ME}) => unknown) => selector({me: ME}),
}));

import {PreferencesProvider} from "../../preferences/Preferences";
import {GitRootsPanel} from "./GitRootsPanel";

const roots: Root[] = [];

async function render(): Promise<HTMLElement> {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  roots.push(root);
  await act(async () => {
    root.render(
      <MemoryRouter>
        <PreferencesProvider>
          <GitRootsPanel onError={() => undefined} />
        </PreferencesProvider>
      </MemoryRouter>,
    );
  });
  return container;
}

function setInputValue(input: HTMLInputElement, value: string) {
  const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value")?.set;
  setter?.call(input, value);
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
  mocks.gitRoots.mockClear();
  mocks.setGitRoots.mockClear();
});

afterEach(() => {
  for (const root of roots.splice(0)) {
    act(() => root.unmount());
  }
  document.body.innerHTML = "";
});

describe("仓库目录面板", () => {
  it("非平台超管看不到配置入口，也不发请求", async () => {
    ME = {platform_admin: false};
    const container = await render();

    expect(container.textContent).toContain("仓库目录只对平台超管开放");
    expect(mocks.gitRoots).not.toHaveBeenCalled();
  });

  it("列出 .env 与界面条目，区分来源", async () => {
    ME = {platform_admin: true};
    const container = await render();

    expect(mocks.gitRoots).toHaveBeenCalled();
    expect(container.textContent).toContain("D:/github/team-repo");
    expect(container.textContent).toContain("运维配置（.env）");
    expect(container.textContent).toContain("D:/github/sandbox");
    expect(container.textContent).toContain("界面添加");
  });

  it("添加时把新路径并进界面那一份，整表提交", async () => {
    ME = {platform_admin: true};
    const container = await render();

    const input = container.querySelector("input[placeholder]") as HTMLInputElement;
    await act(async () => {
      setInputValue(input, "D:/github/new-repo");
    });

    const add = [...container.querySelectorAll("button")].find((btn) => btn.textContent?.includes("添加"));
    await act(async () => {
      add?.click();
    });

    expect(mocks.setGitRoots).toHaveBeenCalledWith(["D:/github/sandbox", "D:/github/new-repo"]);
  });
});
