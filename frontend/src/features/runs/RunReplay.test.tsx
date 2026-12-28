import {act} from "react";
import {createRoot, type Root} from "react-dom/client";
import {afterEach, beforeEach, expect, it, vi} from "vitest";
import {PreferencesProvider} from "../../preferences/Preferences";
import {RunReplay} from "./RunReplay";

const mocks = vi.hoisted(() => ({request: vi.fn(), confirm: vi.fn(), write: true}));
vi.mock("../../api", () => ({request: mocks.request}));
vi.mock("../../stores/auth", () => ({
  useAuth: (select: (state: unknown) => unknown) =>
    select({me: {permissions: mocks.write ? ["write:agents"] : []}, token: null}),
}));
vi.mock("@prism/ui", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@prism/ui")>()),
  confirmDialog: mocks.confirm,
}));
let host: HTMLDivElement;
let root: Root;
const open = vi.fn();
const page = {
  frames: [1, 2].map((seq) => ({
    seq,
    type: `step-${seq}`,
    at: "2026-01-01T00:00:00Z",
    fields: {iteration: seq},
  })),
  next_after: 2,
  checkpoint_revision: "rev/a",
};
beforeEach(() => {
  (globalThis as {IS_REACT_ACT_ENVIRONMENT?: boolean}).IS_REACT_ACT_ENVIRONMENT = true;
  vi.resetAllMocks();
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }));
  mocks.write = true;
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
});
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});
async function click(pattern: RegExp) {
  const button = Array.from(host.querySelectorAll("button")).find((b) => pattern.test(b.textContent ?? ""));
  if (!button) throw new Error(host.textContent ?? "");
  await act(async () => button.click());
}
async function render() {
  await act(async () =>
    root.render(
      <PreferencesProvider>
        <RunReplay runId="r1" onBranch={open} />
      </PreferencesProvider>,
    ),
  );
  await click(/查看回放|View replay/);
}
it("plays, pauses and fetches the next event page without write permission", async () => {
  mocks.write = false;
  mocks.request.mockResolvedValueOnce(page).mockResolvedValueOnce({
    ...page,
    next_after: null,
    frames: [{...page.frames[0], seq: 3, type: "step-3"}],
  });
  await render();
  expect(host.textContent).not.toMatch(/从检查点创建分支|Branch from checkpoint/);
  vi.useFakeTimers();
  await click(/^回放$|^Replay$/);
  await act(async () => {
    vi.advanceTimersByTime(1000);
  });
  expect(host.textContent).toContain("step-2");
  await click(/暂停回放|Pause replay/);
  await click(/加载更多事件|Load more events/);
  expect(mocks.request).toHaveBeenLastCalledWith("/runs/r1/replay?after=2");
  expect(host.textContent).toContain("step-3");
  await click(/上一步|Previous/);
  expect(host.textContent).toContain("step-2");
});
it("confirms a revision and retries opening without creating a duplicate", async () => {
  mocks.request.mockResolvedValueOnce(page).mockResolvedValueOnce({conversation_id: "branch"});
  mocks.confirm.mockResolvedValueOnce(false).mockResolvedValueOnce(true);
  await render();
  await click(/从检查点创建分支|Branch from checkpoint/);
  expect(mocks.request).toHaveBeenCalledTimes(1);
  await click(/从检查点创建分支|Branch from checkpoint/);
  expect(mocks.request).toHaveBeenLastCalledWith("/runs/r1/checkpoint/branch?revision=rev%2Fa", {
    method: "POST",
  });
  open.mockRejectedValueOnce(new Error("offline")).mockResolvedValueOnce(undefined);
  await click(/打开分支会话|Open branch chat/);
  expect(host.textContent).toContain("offline");
  await click(/打开分支会话|Open branch chat/);
  expect(open).toHaveBeenCalledWith("branch");
  expect(mocks.request).toHaveBeenCalledTimes(2);
});
it("can recover from a read error and show empty history", async () => {
  mocks.request
    .mockRejectedValueOnce(new Error("offline"))
    .mockResolvedValueOnce({frames: [], next_after: null, checkpoint_revision: null});
  await render();
  expect(host.textContent).toContain("offline");
  await click(/查看回放|View replay/);
  expect(host.textContent).toMatch(/暂无事件|No events/);
});
