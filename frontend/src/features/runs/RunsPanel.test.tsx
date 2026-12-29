import {act} from "react";
import {createRoot, type Root} from "react-dom/client";
import {afterEach, beforeEach, describe, expect, it, vi} from "vitest";
import {PreferencesProvider} from "../../preferences/Preferences";
import {api} from "../../api";
import type {ContextBreakdown, Run, RunEvent} from "../../types";
import {RunsPanel} from "./RunsPanel";

const run: Run = {
  id: "run-1",
  agent_id: "agent-1",
  conversation_id: "conv-1",
  key_id: "key-1",
  status: "succeeded",
  model: "gpt-4o-mini",
  iterations: 1,
  tool_calls: 0,
  prompt_chars: 120,
  answer_chars: 42,
  error_code: null,
  error_message: null,
  started_at: "2026-01-01T00:00:00Z",
  finished_at: "2026-01-01T00:00:01Z",
};

/** 字符口径的分解（服务端没开 token 估算时的样子）。 */
function charsOnly(): ContextBreakdown {
  return {
    budget_chars: 1000,
    used_chars: 120,
    system_chars: 60,
    agent_prompt_chars: 40,
    skills_chars: 10,
    mode_hint_chars: 0,
    memory_chars: 10,
    summary_chars: 0,
    history_chars: 40,
    tool_result_chars: 0,
    overhead_chars: 20,
    tool_spec_chars: 100,
    kept_messages: 2,
    dropped_messages: 0,
    truncated_newest: false,
    system_parts_known: true,
    over_budget: false,
    request_chars: 220,
  };
}

/** 打开 token 估算后的分解（各分项之和 == 总 token）。 */
function withTokens(): ContextBreakdown {
  return {
    ...charsOnly(),
    budget_tokens: 313,
    used_tokens: 38,
    system_tokens: 19,
    agent_prompt_tokens: 13,
    skills_tokens: 3,
    mode_hint_tokens: 0,
    memory_tokens: 3,
    summary_tokens: 0,
    history_tokens: 13,
    tool_result_tokens: 0,
    overhead_tokens: 6,
    tool_spec_tokens: 32,
    request_tokens: 70,
    token_estimated: true,
    token_source: "chars-3.2",
  };
}

function eventsFor(context: ContextBreakdown): RunEvent[] {
  return [
    {
      id: "event-1",
      run_id: run.id,
      seq: 1,
      type: "model.request",
      payload: {context},
      created_at: "2026-01-01T00:00:00Z",
    },
  ];
}

function page<T>(
  items: T[],
  total = items.length,
  limit = 50,
  offset = 0,
): {items: T[]; total: number; limit: number; offset: number} {
  return {items, total, limit, offset};
}

const mounted: {root: Root; container: HTMLElement}[] = [];

afterEach(async () => {
  await act(async () => {
    for (const item of mounted.splice(0)) item.root.unmount();
  });
  document.body.innerHTML = "";
});

async function renderPanel(): Promise<HTMLElement> {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  mounted.push({root, container});
  await act(async () => {
    root.render(
      <PreferencesProvider>
        <RunsPanel agents={[]} onError={() => undefined} />
      </PreferencesProvider>,
    );
  });
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
  return container;
}

/**
 * 运行页的上下文分解要等「点开一条运行」才有内容，
 * 所以这里用 jsdom + createRoot 走真实交互（不是服务端渲染）。
 */
async function openRun(context: ContextBreakdown): Promise<HTMLElement> {
  vi.spyOn(api, "runs").mockResolvedValue(page([run]));
  vi.spyOn(api, "runEvents").mockResolvedValue(page(eventsFor(context)));

  const container = await renderPanel();
  const row = container.querySelector(".run-row");
  expect(row).toBeTruthy();
  await act(async () => {
    row?.dispatchEvent(new MouseEvent("click", {bubbles: true}));
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
  return document.body.querySelector<HTMLElement>(".run-detail-drawer")!;
}

function buttonByLabel(container: HTMLElement, label: string): HTMLButtonElement | null {
  return container.querySelector(`button[aria-label="${label}"]`);
}

beforeEach(() => {
  localStorage.clear();
  localStorage.setItem("agent-platform.theme", "light");
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }));
  (globalThis as {IS_REACT_ACT_ENVIRONMENT?: boolean}).IS_REACT_ACT_ENVIRONMENT = true;
});

it("loads verification events for the overview tab", async () => {
  vi.spyOn(api, "runs").mockResolvedValue(page([]));
  const logs = vi.spyOn(api, "runLogs").mockResolvedValue(
    page([
      {
        id: "check",
        type: "knowledge.verification",
        run_id: "run",
        seq: 1,
        created_at: "2026-01-01T00:00:00Z",
        payload: {outcome: "corrected", cross_checked: true, disagreement: true},
      },
    ]),
  );
  const container = await renderPanel();
  expect(logs).not.toHaveBeenCalled();
  const tabs = Array.from(container.querySelectorAll<HTMLElement>('[role="tab"]'));
  expect(tabs[0].textContent).toContain("运行记录");
  expect(tabs[0].getAttribute("aria-selected")).toBe("true");
  expect(container.querySelector(".run-history-filters button.ui-button")?.textContent).toContain("刷新");
  await act(async () => tabs.find((tab) => tab.textContent === "核验概览")!.click());
  expect(container.querySelector(".run-history-table")?.closest("[hidden]")).toBeTruthy();
  expect(logs).toHaveBeenCalledWith(expect.objectContaining({eventType: "knowledge.verification"}));
  expect(container.textContent).toContain("纠正后通过 1");
  expect(container.textContent).toContain("纠正通过率 100.0%");
  expect(container.textContent).toContain("核验拦截率 0.0%");
  expect(container.textContent).toContain("出现分歧 1");
});

describe("运行页的上下文占用分解", () => {
  it("有 token 估算时给出 token 分项，并标明是估算", async () => {
    const container = await openRun(withTokens());
    const text = container.textContent ?? "";

    expect(text).toContain("最近一轮上下文");
    expect(text).toContain("220 字符");
    expect(text).toContain("70 token（估算）");
    // token 分项单独成表：system / history / tool_result / overhead / tool_spec
    expect(text).toContain("token 占用（估算）");
    expect(container.innerHTML).toContain("<dd>19</dd>");
    expect(container.innerHTML).toContain("<dd>32</dd>");
  });

  it("缺 token 字段时降级显示「—」，不崩也不编数字", async () => {
    const container = await openRun(charsOnly());
    const text = container.textContent ?? "";

    // 字符口径照旧
    expect(text).toContain("220 字符");
    // token 侧没有数据：显示「—」，不铺一张全是「—」的表
    expect(text).toContain("— token（估算）");
    expect(text).not.toContain("token 占用（估算）");
  });

  it("没有上下文分解时不渲染分解区块", async () => {
    vi.spyOn(api, "runs").mockResolvedValue(page([run]));
    vi.spyOn(api, "runEvents").mockResolvedValue(
      page([
        {
          id: "event-1",
          run_id: run.id,
          seq: 1,
          type: "run.started",
          payload: {},
          created_at: "2026-01-01T00:00:00Z",
        },
      ]),
    );

    const container = await renderPanel();
    const row = container.querySelector(".run-row");
    await act(async () => {
      row?.dispatchEvent(new MouseEvent("click", {bubbles: true}));
      await new Promise((resolve) => setTimeout(resolve, 0));
    });

    const drawer = document.body.querySelector(".run-detail-drawer");
    expect(drawer?.textContent).toContain("事件流");
    expect(drawer?.textContent).not.toContain("最近一轮上下文");
  });
});

describe("运行记录表格的分页与筛选", () => {
  it("在抽屉内切换运行，关闭后保留列表", async () => {
    const list = vi.spyOn(api, "runs").mockResolvedValue(page([run, {...run, id: "run-second"}]));
    vi.spyOn(api, "runEvents")
      .mockResolvedValueOnce(page(eventsFor(withTokens())))
      .mockResolvedValue(page([]));
    const container = await renderPanel();
    expect(document.querySelector(".run-detail-drawer")).toBeNull();
    const rows = container.querySelectorAll<HTMLElement>(".run-row");
    await act(async () => rows[0].click());
    const drawer = document.querySelector<HTMLElement>(".run-detail-drawer")!;
    const [prev, next] = drawer.querySelectorAll<HTMLButtonElement>(".run-detail-nav button");
    expect(prev.disabled).toBe(true);
    expect(drawer.textContent).toContain("最近一轮上下文");
    await act(async () => next.click());
    expect(next.disabled).toBe(true);
    expect(drawer.textContent).toContain("run-second");
    expect(drawer.textContent).not.toContain("最近一轮上下文");
    expect(rows[1].classList.contains("row-selected")).toBe(true);
    await act(async () => prev.click());
    expect(rows[0].classList.contains("row-selected")).toBe(true);
    await act(async () => drawer.querySelector<HTMLButtonElement>(".ui-drawer-close")!.click());
    expect(container.querySelector(".row-selected")).toBeNull();
    expect(list).toHaveBeenCalledTimes(1);
  });

  it("以表格呈现运行，并显示筛选后的总数", async () => {
    vi.spyOn(api, "runs").mockResolvedValue(page([run], 45, 20, 0));
    vi.spyOn(api, "runEvents").mockResolvedValue(page([]));

    const container = await renderPanel();
    const table = container.querySelector('table[aria-label="运行记录"]');
    expect(table).toBeTruthy();
    // 表头是列语义，不是卡片列表
    expect(table?.querySelectorAll("th").length).toBe(7);
    expect(container.querySelectorAll(".run-row").length).toBe(1);
    expect(container.textContent ?? "").toContain("共 45 条");
    expect(container.querySelector('button[aria-current="page"]')?.textContent).toBe("1");
  });

  it("翻页时按新 offset 重新查服务端，而不是在本地切片", async () => {
    const runsSpy = vi.spyOn(api, "runs").mockResolvedValue(page([run], 45, 20, 0));
    vi.spyOn(api, "runEvents").mockResolvedValue(page([]));

    const container = await renderPanel();
    expect(runsSpy).toHaveBeenLastCalledWith(expect.objectContaining({offset: 0, limit: 20}));

    await act(async () => {
      buttonByLabel(container, "下一页")?.click();
      await new Promise((resolve) => setTimeout(resolve, 0));
    });

    expect(runsSpy).toHaveBeenLastCalledWith(expect.objectContaining({offset: 20, limit: 20}));
  });

  it("提交搜索词后带 q 查询，并回到第一页", async () => {
    const runsSpy = vi.spyOn(api, "runs").mockResolvedValue(page([run], 45, 20, 0));
    vi.spyOn(api, "runEvents").mockResolvedValue(page([]));

    const container = await renderPanel();
    await act(async () => {
      buttonByLabel(container, "下一页")?.click();
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
    expect(runsSpy).toHaveBeenLastCalledWith(expect.objectContaining({offset: 20}));

    const input = container.querySelector('input[aria-label="搜索运行 ID 或会话 ID"]') as HTMLInputElement;
    const setValue = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
    await act(async () => {
      setValue?.call(input, "run_abc");
      input.dispatchEvent(new Event("input", {bubbles: true}));
    });
    await act(async () => {
      container
        .querySelector('button[aria-label="搜索"]')
        ?.dispatchEvent(new MouseEvent("click", {bubbles: true}));
      await new Promise((resolve) => setTimeout(resolve, 0));
    });

    expect(runsSpy).toHaveBeenLastCalledWith(expect.objectContaining({q: "run_abc", offset: 0}));
  });
});
