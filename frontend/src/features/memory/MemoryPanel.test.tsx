import {act} from "react";
import {createRoot} from "react-dom/client";
import {MemoryRouter} from "react-router-dom";
import {expect, it, vi} from "vitest";
import {api} from "../../api";
import {PreferencesProvider} from "../../preferences/Preferences";
import type {Agent, Me, Memory} from "../../types";
import {MemoryAtlas} from "./MemoryAtlas";
import {MemoryList} from "./MemoryList";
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

it("把记忆、画布、待审和策略分成四个页签，列表不再和审核表单挤在同一张卡片里", async () => {
  const {root} = await render();
  try {
    expect([...document.querySelectorAll('[role="tab"]')].map((item) => item.textContent)).toEqual([
      "记忆",
      "记忆画布",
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

it("记忆表格在首次加载和刷新时显示进度，旧请求不会提前结束加载", async () => {
  const {container, root} = mount();
  const page = {items: memories, total: 2, limit: 20, offset: 0};
  const pending: ((value: typeof page) => void)[] = [];
  vi.spyOn(api, "memories").mockImplementation(() => new Promise((resolve) => pending.push(resolve)));
  const onError = vi.fn();
  const show = (reloadKey: number) =>
    act(async () =>
      root.render(
        <PreferencesProvider>
          <MemoryList
            agents={agents}
            scope=""
            canWrite
            reloadKey={reloadKey}
            initialFocus={null}
            onError={onError}
            onChanged={vi.fn()}
            onScope={vi.fn()}
            onCreate={vi.fn()}
            onTransfer={vi.fn()}
          />
        </PreferencesProvider>,
      ),
    );
  try {
    await show(0);
    expect(container.textContent).toContain("加载中…");
    await act(async () => pending[0](page));
    expect(container.textContent).not.toContain("加载中…");
    await show(1);
    await show(2);
    await act(async () => pending[1]({...page, items: []}));
    expect(container.textContent).toContain("加载中…");
    expect(container.textContent).toContain(memories[0].content);
    await act(async () => pending[2](page));
    expect(container.textContent).not.toContain("加载中…");
  } finally {
    await act(async () => root.unmount());
    container.remove();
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

it("画布按范围归组，缩放后按需打开卡片详情", async () => {
  const {root} = await render();
  const detail = vi.spyOn(api, "memoryDetail").mockResolvedValue({
    ...memories[0],
    quote: "来源原文",
    importance: "high",
    confidence: "high",
    occurred_at: "",
    evidence: [],
  });
  try {
    await act(async () => tab("记忆画布").click());
    expect(document.querySelectorAll(".atlas-hub")).toHaveLength(2);
    expect(document.querySelectorAll(".atlas-note")).toHaveLength(2);
    expect(detail).not.toHaveBeenCalled();
    const world = document.querySelector<HTMLElement>(".atlas-world")!;
    const before = world.style.transform;
    await act(async () =>
      document.querySelector<HTMLButtonElement>('button[aria-label="放大画布"]')?.click(),
    );
    expect(world.style.transform).not.toBe(before);
    await act(async () => button("回到全景").click());
    const note = [...document.querySelectorAll<HTMLButtonElement>(".atlas-note")].find((b) =>
      b.textContent?.includes(memories[0].content),
    )!;
    await act(async () => note.click());
    expect(detail).toHaveBeenCalledWith("m1");
    expect(document.body.textContent).toContain("来源原文");
  } finally {
    await act(async () => root.unmount());
    document.body.innerHTML = "";
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  }
});

it("只读画布隐藏待审入口，切换范围后忽略旧请求", async () => {
  const {root} = mount();
  const review = vi.spyOn(api, "memoryReview");
  const result = {items: [memories[0]], total: 1, offset: 0, limit: 100};
  let resolve!: (data: typeof result) => void;
  vi.spyOn(api, "memories")
    .mockImplementationOnce(
      () =>
        new Promise<typeof result>((done) => {
          resolve = done;
        }),
    )
    .mockResolvedValue({...result, items: [memories[1]]});
  const show = (scope: string) =>
    act(async () =>
      root.render(
        <PreferencesProvider>
          <MemoryAtlas key={scope} agents={agents} scope={scope} canWrite={false} />
        </PreferencesProvider>,
      ),
    );
  try {
    await show("a2");
    await show("a1");
    await act(async () => resolve(result));
    expect(document.body.textContent).toContain(memories[1].content);
    expect(document.body.textContent).not.toContain(memories[0].content);
    expect(document.body.textContent).not.toContain("待审");
    expect(review).not.toHaveBeenCalled();
  } finally {
    await act(async () => root.unmount());
    document.body.innerHTML = "";
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  }
});

it("画布重试后按实际页长加载，同标签合并并可按正文过滤", async () => {
  const {root} = await render();
  const rows = memories.map((item) => ({...item, tags: ["项目"]}));
  const fetchPage = vi
    .mocked(api.memories)
    .mockRejectedValueOnce(new Error("offline"))
    .mockResolvedValueOnce({items: rows.slice(0, 1), total: 2, limit: 1, offset: 0})
    .mockResolvedValueOnce({items: rows.slice(1), total: 2, limit: 1, offset: 1});
  try {
    await act(async () => tab("记忆画布").click());
    await act(async () => button("重试").click());
    await act(async () => button("加载更多").click());
    expect(fetchPage).toHaveBeenLastCalledWith(undefined, 100, 1, undefined);
    expect(document.querySelectorAll(".atlas-hub")).toHaveLength(1);
    expect(document.querySelectorAll(".atlas-note")).toHaveLength(2);
    const input = document.querySelector<HTMLInputElement>('[aria-label="搜索已加载的记忆"]')!;
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set?.call(input, "退款");
      input.dispatchEvent(new Event("input", {bubbles: true}));
    });
    expect(document.querySelectorAll(".atlas-note")).toHaveLength(1);
    expect(document.querySelector(".atlas-note")?.textContent).toContain("退款");
  } finally {
    await act(async () => root.unmount());
    document.body.innerHTML = "";
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  }
});

it("卡片拖动同步连线，重置布局恢复位置，缩略图可返回全景", async () => {
  const {root} = await render();
  try {
    await act(async () => tab("记忆画布").click());
    await act(async () => button("暂停动效").click());
    expect(document.querySelector(".atlas-motion")).toBeNull();
    await act(async () => button("播放动效").click());
    expect(document.querySelector(".atlas-motion")).not.toBeNull();
    const card = document.querySelector<HTMLButtonElement>(".atlas-note")!;
    card.setPointerCapture = vi.fn();
    card.hasPointerCapture = () => true;
    const initial = card.style.left;
    const fire = (type: string, x: number) =>
      card.dispatchEvent(
        new PointerEvent(type, {
          bubbles: true,
          button: 0,
          pointerId: 1,
          isPrimary: true,
          clientX: x,
          clientY: 60,
        }),
      );
    await act(async () => {
      fire("pointerdown", 150);
      fire("pointermove", 100);
      fire("pointerup", 100);
      card.dispatchEvent(new MouseEvent("click", {bubbles: true, detail: 1}));
    });
    expect(card.style.left).not.toBe(initial);
    expect(Number(document.querySelector(".atlas-group line")?.getAttribute("x2"))).toBeCloseTo(
      Number.parseFloat(card.style.left),
      2,
    );
    expect(document.body.textContent).not.toContain("记忆详情");
    await act(async () => button("重置布局").click());
    expect(card.style.left).toBe(initial);
    await act(async () =>
      document.querySelector<HTMLButtonElement>('button[aria-label="放大画布"]')?.click(),
    );
    const mini = document.querySelector<HTMLButtonElement>(".atlas-mini")!;
    await act(async () => mini.click());
    expect(document.querySelector(".atlas-mini")).toBeNull();
  } finally {
    await act(async () => root.unmount());
    document.body.innerHTML = "";
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  }
});
