import {act} from "react";
import {createRoot} from "react-dom/client";
import {MemoryRouter} from "react-router-dom";
import {expect, it, vi} from "vitest";
import {api} from "../../api";
import {PreferencesProvider} from "../../preferences/Preferences";
import type {Agent, Me, Memory} from "../../types";
import {MemoryPanel} from "./MemoryPanel";

const agents: Agent[] = [
  {id: "a1", name: "客服助手"},
  {id: "a2", name: "运维助手"},
] as Agent[];

const memories: Memory[] = [
  {
    id: "m1",
    agent_id: null,
    content: "项目统一使用深色主题",
    tags: [],
    source_conversation_id: null,
    created_at: "2026-12-05T08:39:18Z",
  },
  {
    id: "m2",
    agent_id: "a1",
    content: "客服话术里不要承诺退款时效",
    tags: [],
    source_conversation_id: null,
    created_at: "2026-12-05T08:39:21Z",
  },
];

const me = {permissions: ["write:agents"]} as Me;

function mount() {
  vi.stubGlobal("matchMedia", () => ({matches: false, addEventListener() {}, removeEventListener() {}}));
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  return {container, root};
}

function button(label: string): HTMLButtonElement {
  const found = [...document.querySelectorAll("button")].find((item) => item.textContent?.trim() === label);
  if (!found) throw new Error(`找不到按钮：${label}`);
  return found as HTMLButtonElement;
}

function tab(label: string): HTMLButtonElement {
  const found = [...document.querySelectorAll<HTMLButtonElement>('[role="tab"]')].find((item) =>
    item.textContent?.includes(label),
  );
  if (!found) throw new Error(`找不到页签：${label}`);
  return found;
}

async function render() {
  const {container, root} = mount();
  vi.spyOn(api, "memories").mockResolvedValue({items: memories, total: 2, limit: 20, offset: 0});
  vi.spyOn(api, "memoryStats").mockResolvedValue({atoms: 2, candidates: 1, raw_events: 4, episodes: 0});
  vi.spyOn(api, "memoryTokens").mockResolvedValue([]);
  await act(async () =>
    root.render(
      <MemoryRouter>
        <PreferencesProvider>
          <MemoryPanel agents={agents} me={me} onError={vi.fn()} initialFocus={null} />
        </PreferencesProvider>
      </MemoryRouter>,
    ),
  );
  return {container, root};
}

it("把记忆、待审和策略分成三个页签，列表不再和审核表单挤在同一张卡片里", async () => {
  const {root} = await render();
  try {
    expect([...document.querySelectorAll('[role="tab"]')].map((item) => item.textContent)).toEqual([
      "记忆",
      "待审 1",
      "策略与接入",
    ]);

    // 列表页：列头、总数、范围列显示 Agent 名而不是 "Agent"。
    const headers = [...document.querySelectorAll(".memory-table-wrap th")].map((th) => th.textContent);
    expect(headers).toEqual(["内容", "范围", "时间", "操作"]);
    expect(document.body.textContent).toContain("共 2 条");
    expect(document.body.textContent).toContain("客服助手");

    // 待审页：没选 Agent 时给可点的 Agent 列表，而不是一个空下拉框。
    await act(async () => tab("待审").click());
    expect(document.body.textContent).toContain("待审按 Agent 隔离");
    expect(document.querySelectorAll(".memory-agent-chip").length).toBe(2);

    // 策略与接入：表单和接入配置独立成卡片，不再挂在列表下面。
    await act(async () => tab("策略与接入").click());
    expect(document.body.textContent).toContain("强记忆与审阅");
    expect(document.body.textContent).toContain("MCP 接入（多终端共享）");
  } finally {
    await act(async () => root.unmount());
    document.body.innerHTML = "";
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  }
});

it("删除记忆要先确认，取消就不再调用删除接口", async () => {
  const {root} = await render();
  const remove = vi.spyOn(api, "deleteMemory").mockResolvedValue(undefined);
  try {
    const trash = document.querySelector<HTMLButtonElement>('button[aria-label="删除"]');
    expect(trash).not.toBeNull();
    await act(async () => trash?.click());
    expect(document.body.textContent).toContain("删除这条记忆？");

    await act(async () => button("取消").click());
    expect(remove).not.toHaveBeenCalled();

    await act(async () => document.querySelector<HTMLButtonElement>('button[aria-label="删除"]')?.click());
    await act(async () => button("删除").click());
    expect(remove).toHaveBeenCalledWith("m1");
  } finally {
    await act(async () => root.unmount());
    document.body.innerHTML = "";
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  }
});
