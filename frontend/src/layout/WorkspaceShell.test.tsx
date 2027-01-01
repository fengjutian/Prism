import {act} from "react";
import {createRoot} from "react-dom/client";
import {MemoryRouter} from "react-router-dom";
import {expect, it, vi} from "vitest";
import {PreferencesProvider} from "../preferences/Preferences";
import {useWorkspace} from "../stores/workspace";
import type {Agent} from "../types";
import {WorkspaceShell} from "./WorkspaceShell";

vi.mock("../desktop/useServerStatus", () => ({useServerStatus: () => ({})}));

it("opens the office section on deep links and keeps app shortcuts when collapsed", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("matchMedia", () => ({
    matches: true,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }));
  const host = document.createElement("div");
  const root = createRoot(host);
  try {
    await act(async () =>
      root.render(
        <MemoryRouter initialEntries={["/office/excel"]}>
          <PreferencesProvider>
            <WorkspaceShell>
              <div />
            </WorkspaceShell>
          </PreferencesProvider>
        </MemoryRouter>,
      ),
    );
    expect(Array.from(host.querySelectorAll(".office-app-label small"), (el) => el.textContent)).toEqual([
      "Word",
      "Excel",
      "PPT",
      "Visio",
      "MindMap",
    ]);
    expect(host.querySelector(".is-selected .office-app-label small")?.textContent).toBe("Excel");
    await act(async () => host.querySelector<HTMLElement>('[aria-label="收起主导航"]')!.click());
    expect(host.querySelectorAll(".office-shortcut")).toHaveLength(5);
    await act(async () => host.querySelector<HTMLElement>('.office-shortcut[aria-label="Visio"]')!.click());
    expect(host.querySelector('.office-shortcut[aria-current="page"]')?.getAttribute("aria-label")).toBe(
      "Visio",
    );
  } finally {
    await act(async () => root.unmount());
    vi.unstubAllGlobals();
  }
});

it("keeps every pinned agent in order when an unpinned agent is active", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("matchMedia", () => ({
    matches: true,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }));
  const previous = useWorkspace.getState();
  const agents = Array.from({length: 13}, (_, i) => ({id: String(i), name: `Agent ${i}`}) as Agent);
  const ids = agents.slice(1).map((agent) => agent.id);
  const host = document.createElement("div");
  const root = createRoot(host);
  try {
    useWorkspace.setState({agents, evalAgents: [], activeAgentId: "0", dockAgentIds: ids});
    await act(async () =>
      root.render(
        <MemoryRouter initialEntries={["/chat"]}>
          <PreferencesProvider>
            <WorkspaceShell>
              <div />
            </WorkspaceShell>
          </PreferencesProvider>
        </MemoryRouter>,
      ),
    );
    const dock = host.querySelector(".workspace-agent-strip > .agent-list");
    expect(
      Array.from(dock!.querySelectorAll<HTMLElement>("[data-agent-id]"), (node) => node.dataset.agentId),
    ).toEqual(ids);
    expect(host.querySelector(".workspace-agent-strip > .agent-more")).toBeTruthy();
    await act(async () => useWorkspace.setState({activeAgentId: "12"}));
    expect(dock!.querySelector<HTMLElement>(".active")?.dataset.agentId).toBe("12");
  } finally {
    await act(async () => root.unmount());
    useWorkspace.setState(previous);
    vi.unstubAllGlobals();
  }
});
