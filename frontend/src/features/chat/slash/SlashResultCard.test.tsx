import {beforeEach, describe, expect, it, vi} from "vitest";
import {renderToStaticMarkup} from "react-dom/server";
import {PreferencesProvider} from "../../../preferences/Preferences";
import {SlashResultCard} from "./SlashResultCard";
import type {SlashResult} from "../../../stores/chat";

function render(card: SlashResult): string {
  return renderToStaticMarkup(
    <PreferencesProvider>
      <SlashResultCard card={card} />
    </PreferencesProvider>,
  );
}

function card(overrides: Partial<SlashResult>): SlashResult {
  return {
    id: "c1",
    command: "/status",
    title: "会话状态",
    content: "会话：测试会话",
    data: null,
    createdAt: "2026-12-03T06:00:00Z",
    ...overrides,
  };
}

beforeEach(() => {
  localStorage.clear();
  localStorage.setItem("agent-platform.theme", "light");
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }));
});

describe("斜杠命令结果卡片", () => {
  it("正文与命令名始终显示", () => {
    const html = render(card({}));
    expect(html).toContain("会话状态");
    expect(html).toContain("/status");
    expect(html).toContain("会话：测试会话");
  });

  it("/compact 展示压缩前后与节省字符", () => {
    const html = render(
      card({
        command: "/compact",
        title: "会话压缩",
        content: "已压缩 4 条历史（累计覆盖 4/6 条）。",
        data: {compressed: true, before_chars: 1200, after_chars: 300, saved_chars: 900, covered_messages: 4},
      }),
    );
    expect(html).toContain("压缩前");
    expect(html).toContain("1200");
    expect(html).toContain("900");
    expect(html).toContain("已覆盖");
  });

  it("/memory 列出记忆而不是丢一段 JSON", () => {
    const html = render(
      card({
        command: "/memory",
        title: "长期记忆",
        content: "共 1 条",
        data: {memories: [{id: "m1", content: "偏好深色主题", scope: "Agent"}]},
      }),
    );
    expect(html).toContain("偏好深色主题");
    expect(html).toContain("Agent");
    expect(html).not.toContain("结构化数据");
  });

  it("不认识的命令落到可折叠的 JSON", () => {
    const html = render(card({command: "/future", title: "未来命令", data: {foo: "bar"}}));
    expect(html).toContain("结构化数据");
    expect(html).toContain("foo");
  });
});
