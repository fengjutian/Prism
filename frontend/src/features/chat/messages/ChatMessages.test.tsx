import {beforeEach, describe, expect, it, vi} from "vitest";
import {renderToStaticMarkup} from "react-dom/server";
import {flushSync} from "react-dom";
import {createRoot} from "react-dom/client";
import type {ComponentProps} from "react";
import {PreferencesProvider} from "../../../preferences/Preferences";
import {bubblePositions, ChatMessages, ReasoningBlock} from "./ChatMessages";
import type {Agent, Message} from "../../../types";

const agent: Agent = {
  id: "a1",
  name: "会议纪要助手",
  description: null,
  system_prompt: "",
  model: "local:minimax",
  supports_image_input: false,
  skill_names: [],
  created_at: "2026-12-03T06:00:00Z",
  updated_at: "2026-12-03T06:00:00Z",
};

function message(overrides: Partial<Message>): Message {
  return {
    id: "m1",
    conversation_id: "c1",
    role: "assistant",
    content: "",
    created_at: "2026-12-03T06:00:00Z",
    ...overrides,
  };
}

function render(props: Partial<ComponentProps<typeof ChatMessages>> = {}): string {
  return renderToStaticMarkup(
    <PreferencesProvider>
      <ChatMessages
        conversationId="c1"
        messages={[]}
        agent={agent}
        busy={false}
        pendingText=""
        streamText=""
        streamLogs={[]}
        {...props}
      />
    </PreferencesProvider>,
  );
}

it("exposes completed files and links the matching filename without expanding tool details", () => {
  const id = "11223344-aaaa-1111-bbbb-123456789abc";
  const result = {artifact_id: id, filename: "ppt-create_deck.pptx"};
  const html = render({
    messages: [message({content: "文件：`ppt-create_deck.pptx`，`not-created.pptx`"})],
    results: [
      {
        tool: "ppt.create_deck",
        status: "succeeded",
        completedAt: 1,
        renderer: "",
        errorCode: "",
        errorMessage: "",
        result,
      },
    ],
  });
  expect(html).toContain("run-attachment-name");
  expect(html).toContain("下载 ppt-create_deck.pptx");
  expect(html).toContain("预览");
  expect(html).not.toContain("<code>ppt-create_deck.pptx</code>");
  expect(html).toContain("not-created.pptx");
});

it("shows a saved review outcome without exposing the draft", () => {
  const html = render({
    messages: [
      message({
        content: "已核对",
        verification: {
          outcome: "corrected",
          risk: "L2",
          checked: 1,
          supported: 1,
          attempts: 2,
          sources: ["K1"],
        },
      }),
    ],
  });
  expect(html).toContain("已纠正并通过核验");
  expect(html).toContain("L2");
});

it("follows streaming reasoning until scrolled away and resumes at the bottom", () => {
  const container = document.createElement("div");
  const root = createRoot(container);
  const show = (text: string, streaming = true) =>
    flushSync(() =>
      root.render(
        <PreferencesProvider>
          <ReasoningBlock text={text} streaming={streaming} />
        </PreferencesProvider>,
      ),
    );
  try {
    show("a");
    const body = container.querySelector<HTMLElement>(".reasoning-body")!;
    Object.defineProperties(body, {scrollHeight: {value: 500}, clientHeight: {value: 240}});
    show("ab");
    expect(body.scrollTop).toBe(500);
    body.scrollTop = 100;
    body.dispatchEvent(new Event("scroll"));
    show("abc");
    expect(body.scrollTop).toBe(100);
    body.scrollTop = 260;
    body.dispatchEvent(new Event("scroll"));
    show("abcd");
    expect(body.scrollTop).toBe(500);
    expect(container.querySelector(".reasoning-pulse")).toBeTruthy();
    show("abcd", false);
    expect(container.querySelector(".reasoning-pulse")).toBeNull();
  } finally {
    flushSync(() => root.unmount());
  }
});

it("上翻后提示新消息，点击后恢复跟随，手动到底或切换会话时清除提示", async () => {
  const container = document.createElement("div");
  const root = createRoot(container);
  const show = (streamText: string, conversationId = "c1") =>
    flushSync(() => {
      root.render(
        <PreferencesProvider>
          <ChatMessages
            conversationId={conversationId}
            messages={[]}
            agent={agent}
            busy
            pendingText="question"
            streamText={streamText}
            streamLogs={[]}
          />
        </PreferencesProvider>,
      );
    });
  const button = () => container.querySelector<HTMLElement>(".chat-new-messages");
  try {
    show("a");
    const list = container.querySelector<HTMLElement>(".chat-message-list")!;
    let height = 900;
    Object.defineProperties(list, {scrollHeight: {get: () => height}, clientHeight: {value: 300}});
    const scroll = (top: number) => {
      list.scrollTop = top;
      flushSync(() => list.dispatchEvent(new Event("scroll")));
    };
    scroll(120);
    show("a");
    expect(button()).toBeNull();
    const latest = container.querySelector<HTMLElement>(".chat-jump-latest");
    expect(latest?.textContent).toContain("回到最新");
    flushSync(() => latest?.click());
    expect(list.scrollTop).toBe(height);
    scroll(120);
    show("ab");
    expect(list.scrollTop).toBe(120);
    expect(button()?.textContent).toContain("有新消息");
    flushSync(() => button()?.click());
    expect(list.scrollTop).toBe(height);
    expect(button()).toBeNull();
    height += 500;
    show("abc");
    expect(list.scrollTop).toBe(height);
    scroll(120);
    show("abcd");
    expect(button()).toBeTruthy();
    scroll(height - 300);
    await vi.waitFor(() => expect(button()).toBeNull());
    scroll(120);
    show("abcde");
    expect(button()).toBeTruthy();
    show("other", "c2");
    expect(button()).toBeNull();
  } finally {
    flushSync(() => root.unmount());
  }
});

it("reuses one transcript while replacing messages and navigation on a conversation switch", () => {
  const container = document.createElement("div");
  const root = createRoot(container);
  const first = message({id: "m1", role: "user", content: "First question"});
  const second = message({id: "m2", conversation_id: "c2", role: "user", content: "Second question"});
  function show(conversationId: string) {
    flushSync(() =>
      root.render(
        <PreferencesProvider>
          <ChatMessages
            conversationId={conversationId}
            messages={[first, second]}
            agent={agent}
            busy={false}
            pendingText=""
            streamText=""
            streamLogs={[]}
          />
        </PreferencesProvider>,
      ),
    );
  }
  try {
    show("c1");
    const transcript = container.querySelector(".chat-message-list");
    expect(transcript?.textContent).toContain("First question");
    show("c2");
    expect([...container.querySelectorAll(".chat-message-list")]).toEqual([transcript]);
    expect(transcript?.textContent).toContain("Second question");
    expect(transcript?.textContent).not.toContain("First question");
    expect(container.querySelectorAll(".chat-question-nav button")).toHaveLength(1);
  } finally {
    flushSync(() => root.unmount());
  }
});

it("renders matching navigation markers for questions and answers", () => {
  const html = render({
    messages: [
      message({id: "u1", role: "user", content: "问题"}),
      message({id: "a1", content: "回答一"}),
      message({id: "a2", content: "回答二"}),
    ],
  });
  const answerNav = html.split('class="chat-answer-nav"')[1]?.split("</nav>")[0] ?? "";
  expect(html).toContain('class="chat-question-nav"');
  expect(answerNav.match(/<button/g)).toHaveLength(2);
  expect(answerNav).toContain("第 1 轮回答");
  expect(answerNav).toContain("第 2 轮回答");
});

it("renders reply actions in the footer only for saved assistant messages", () => {
  const renderActions = vi.fn(() => <button type="button">Reply actions</button>);
  const html = render({
    messages: [message({id: "user", role: "user"}), message({id: "saved", content: "Saved reply"})],
    busy: true,
    streamText: "Streaming reply",
    renderActions,
  });
  expect(renderActions).toHaveBeenCalledExactlyOnceWith("saved", "Saved reply");
  expect(html).toMatch(/cs-message__footer[^>]*>.*Reply actions/);
});

it("lists explicit source URLs once and skips code snippets", () => {
  const html = render({
    messages: [
      message({
        content:
          "[报告](https://example.org/report)\nhttps://example.org/report。\n```\nhttps://example.org/code\n```",
      }),
    ],
  });
  const sources = html.split('class="reply-sources"')[1] ?? "";
  expect(sources.match(/href="https:\/\/example\.org\/report"/g)).toHaveLength(1);
  expect(sources).not.toContain("https://example.org/code");
});

beforeEach(() => {
  localStorage.clear();
  localStorage.setItem("agent-platform.theme", "light");
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }));
});

describe("气泡位置", () => {
  it("同一方连续出现时区分首、中、尾", () => {
    const positions = bubblePositions([
      {id: "1", role: "user", content: ""},
      {id: "2", role: "assistant", content: ""},
      {id: "3", role: "assistant", content: ""},
    ]);
    expect(positions).toEqual(["single", "first", "last"]);
  });

  it("只有一条时是 single", () => {
    expect(bubblePositions([{id: "1", role: "assistant", content: ""}])).toEqual(["single"]);
  });
});

describe("对话消息区", () => {
  it("助手回复按 Markdown 渲染，不再把 ** 当普通文本", () => {
    const html = render({
      messages: [
        message({
          role: "assistant",
          content:
            '请提供与"南极"相关的会议记录。我将整理为：\n\n- **已确认决策**\n- **待办事项**（事项、负责人、截止日期）',
        }),
      ],
    });
    expect(html).toContain("<strong>已确认决策</strong>");
    expect(html).toContain("<strong>待办事项</strong>");
    expect(html).not.toContain("**");
  });

  it("用户消息按纯文本显示", () => {
    const html = render({messages: [message({role: "user", content: "南极"})]});
    expect(html).toContain("南极");
    expect(html).toContain("chat-message-plain");
  });

  it("每条消息都带发送者与头像", () => {
    const html = render({messages: [message({role: "assistant", content: "你好"})]});
    expect(html).toContain("会议纪要助手");
    expect(html).toContain("cs-avatar");
  });

  it("模型还没出字时显示「正在思考」而不是空气泡", () => {
    const html = render({busy: true, pendingText: "南极"});
    expect(html).toContain("正在思考");
    expect(html).toContain("chat-message-plain");
    expect(html).not.toContain("<strong>");
  });

  it("只在实际重试等待期间显示倒计时", () => {
    const now = Date.now();
    const view = (until: number) =>
      render({
        busy: true,
        runStartedAt: now,
        runProgress: {turn: 1, retry: {kind: "rate_limit", until}},
      });
    expect(view(now + 5000)).toContain("模型请求受限，5 秒后自动重试");
    expect(view(now - 1)).not.toContain("自动重试");
  });

  it("从本次发送时间起算等待时长", () => {
    const html = render({
      busy: true,
      runStartedAt: Date.now() - 65_000,
      runProgress: {turn: 2, turnStartedAt: Date.now()},
    });
    expect(html).toContain("第 2 轮 · 等待模型响应");
    expect(html).toContain("已等待 1:05");
  });

  it("本轮等待满 30 秒提示响应较慢，开始生成后移除提示", () => {
    const props = {busy: true, runStartedAt: Date.now() - 65_000};
    const progress = {turn: 2, turnStartedAt: Date.now() - 30_000};
    expect(render({...props, runProgress: progress})).toContain("模型响应较慢");
    expect(render({...props, runProgress: {...progress, output: "answer"}})).not.toContain("模型响应较慢");
  });

  it("首次等待时显示已发送、可用工具和当前阶段", () => {
    const html = render({
      busy: true,
      runStartedAt: Date.now(),
      runProgress: {turn: 1, capabilities: {phase: "execute", reason: "", offered: 65, calls: 0, probes: 0}},
    });
    expect(html).toContain("已发送任务请求");
    expect(html).toContain("本轮可用工具 65 个，尚未调用");
    expect(html).toContain("第 1 轮 · 等待模型响应");
  });

  it("显示能力探测和重新规划的实际原因", () => {
    const html = render({
      busy: true,
      runStartedAt: Date.now(),
      runProgress: {
        turn: 3,
        capabilities: {phase: "replan", reason: "unavailable", offered: 6, calls: 5, probes: 3},
      },
    });
    expect(html).toContain("正在重新规划");
    expect(html).toContain("未找到所需工具");
    expect(html).toContain("本轮提供 6 个工具 · 此前调用 5 次 · 其中探测 3 次");
  });

  it("shows the reason and paths for an approved or automatic move", () => {
    const tool = "local_directory.move";
    const html = render({
      busy: true,
      runStartedAt: Date.now(),
      streamTools: [tool, tool + ":succeeded"],
      results: [
        {
          tool,
          status: "succeeded",
          completedAt: Date.now(),
          renderer: "",
          errorCode: "",
          errorMessage: "",
          result: {path: "a.txt", destination: "sub/b.txt", purpose: "整理文件"},
        },
      ],
    });
    expect(html).toContain("a.txt → sub/b.txt");
    expect(html).toContain("整理文件");
  });

  it("直接显示运行中的工具和实时日志", () => {
    const html = render({
      busy: true,
      runStartedAt: Date.now(),
      runProgress: {turn: 4, tool: "artifact.files", status: "succeeded"},
      streamTools: [
        "workspace.list",
        "workspace.list:succeeded",
        "artifact.files",
        "artifact.files:succeeded",
      ],
      streamLogs: ["stdout\tartifact.files\t正在读取工作目录"],
    });

    expect(html).toContain("run-activity");
    expect(html).toContain("artifact.files");
    expect(html).toContain("succeeded");
    expect(html).toContain("正在读取工作目录");
  });

  it("流式思考过程单独显示在正文之前", () => {
    const html = render({
      busy: true,
      pendingText: "南极",
      streamReasoning: "先确认用户的问题，再组织回答。",
    });
    expect(html).toContain("思考过程");
    expect(html).toContain("先确认用户的问题，再组织回答。");
    // 思考内容不算正文：没有正文气泡时仍显示实时思考块。
    expect(html).toContain("is-live");
  });

  it("历史消息里的思考过程仍然显示在正文之前", () => {
    const html = render({
      messages: [message({content: "最终答案", reasoning: "先检查证据，再组织回答。"})],
    });
    expect(html).toContain("思考过程");
    expect(html).toContain("先检查证据，再组织回答。");
  });

  it("流式输出按 Markdown 渲染并带运行中标记", () => {
    const html = render({
      busy: true,
      streamText: "**进行中**",
      runStartedAt: Date.now() - 65_000,
      runProgress: {turn: 2},
    });
    expect(html).toContain("<strong>进行中</strong>");
    expect(html).toContain("is-live");
    expect(html).toContain("第 2 轮");
    expect(html).toMatch(/已等待 1:0[56]/);
  });
});
