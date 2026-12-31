/**
 * Preferences context 的两条不变量。
 *
 * 1. **value 引用稳定**：provider 因为父级重渲染而重渲染时，偏好本身没变，
 *    context value 就不该换新对象——否则所有消费者无条件重渲染，`React.memo`
 *    在整棵树上集体失效（`ChatMessages` 里气泡行的记忆化就是这么被抵消的）。
 * 2. **该变的时候必须变**：切语言要真的把新 value 推下去，别为了稳定把响应性弄丢。
 */

import {act, memo, useState} from "react";
import {createRoot} from "react-dom/client";
import type {Root} from "react-dom/client";
import {afterEach, beforeEach, describe, expect, it, vi} from "vitest";

import {PreferencesProvider, usePreferences} from "../Preferences";

const roots: Root[] = [];
const seen: {renders: number; language: string; t: unknown} = {renders: 0, language: "", t: null};
let bump: () => void = () => undefined;
let switchLanguage: (language: "en" | "zh-CN") => void = () => undefined;

const Probe = memo(function Probe() {
  const value = usePreferences();
  seen.renders += 1;
  seen.language = value.language;
  seen.t = value.t;
  switchLanguage = value.setLanguage;
  return null;
});

function Wrapper() {
  const [, setTick] = useState(0);
  bump = () => setTick((tick) => tick + 1);
  return (
    <PreferencesProvider>
      <Probe />
    </PreferencesProvider>
  );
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
  seen.renders = 0;
  seen.language = "";
  seen.t = null;
});

afterEach(() => {
  for (const root of roots.splice(0)) {
    act(() => root.unmount());
  }
  document.body.innerHTML = "";
});

describe("Preferences context", () => {
  it("父级重渲染但偏好没变时，消费者不重渲染", async () => {
    const container = document.createElement("div");
    document.body.appendChild(container);
    const root = createRoot(container);
    roots.push(root);

    await act(async () => {
      root.render(<Wrapper />);
    });
    expect(seen.renders).toBe(1);
    const firstTranslator = seen.t;

    // 模拟「父级因为别的原因重渲染」（流式 token、滚动状态等）
    for (let index = 0; index < 3; index += 1) {
      await act(async () => {
        bump();
      });
    }

    expect(seen.renders).toBe(1);
    expect(seen.t).toBe(firstTranslator);
  });

  it("切语言时 value 更新、消费者重渲染", async () => {
    const container = document.createElement("div");
    document.body.appendChild(container);
    const root = createRoot(container);
    roots.push(root);

    await act(async () => {
      root.render(<Wrapper />);
    });
    const before = seen.t;

    await act(async () => {
      switchLanguage("en");
    });

    expect(seen.language).toBe("en");
    expect(seen.renders).toBeGreaterThan(1);
    expect(seen.t).not.toBe(before);
  });
});
