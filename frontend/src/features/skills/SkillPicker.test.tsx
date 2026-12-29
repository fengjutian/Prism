import {act, useState} from "react";
import {createRoot, type Root} from "react-dom/client";
import {afterEach, beforeEach, expect, it, vi} from "vitest";
import {UIApp} from "@prism/ui";
import {api} from "../../api";
import {ApiError} from "../../client/transport";
import {PreferencesProvider} from "../../preferences/Preferences";
import {SkillPicker} from "./SkillPicker";

const auth = vi.hoisted(() => ({permissions: ["write:skills"]}));
vi.mock("../../stores/auth", () => ({
  useAuth: (select: (state: {me: typeof auth}) => unknown) => select({me: auth}),
}));

let root: Root;
let host: HTMLDivElement;
const local = {
  id: "meeting",
  name: "meeting-notes",
  description: "Meeting summary",
  resources: [],
  installed: false,
};
const installed = {
  ...local,
  enabled: true,
  instructions: "",
  package_dir: "",
  package_source: "hub:meeting",
  created_at: "",
  updated_at: "",
};
const market = {slug: "language", name: "Language", description: "翻译", version: "1.0"};
function Form({initial}: {initial: string[]}) {
  const [bound, setBound] = useState(initial);
  return (
    <PreferencesProvider>
      <SkillPicker
        bound={bound}
        writable
        onToggle={(name, checked) => setBound(checked ? [...bound, name] : bound.filter((s) => s !== name))}
      />
    </PreferencesProvider>
  );
}
async function mount(initial: string[] = []) {
  await act(async () => root.render(<Form initial={initial} />));
  await act(async () => vi.advanceTimersByTimeAsync(300));
}
function button(label: string) {
  return [...host.querySelectorAll("button")].find((b) => b.textContent?.includes(label))!;
}
async function search(value: string) {
  const input = host.querySelector("input")!;
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set?.call(input, value);
    input.dispatchEvent(new Event("input", {bubbles: true}));
  });
}
beforeEach(() => {
  vi.useFakeTimers();
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }));
  auth.permissions = ["write:skills"];
  host = document.body.appendChild(document.createElement("div"));
  root = createRoot(host);
  vi.spyOn(api, "skills").mockResolvedValue({
    items: [
      {
        id: "1",
        name: "code-review",
        description: "Review changes",
        enabled: true,
        package_source: "builtin:code-review",
      },
      {id: "2", name: "debug", description: "Troubleshoot", enabled: false},
    ],
    offset: 0,
    limit: 100,
    total: 2,
  });
  vi.spyOn(api, "skillHub").mockResolvedValue({items: [local], total: 1, offset: 0, limit: 100});
  vi.spyOn(api, "searchOnlineSkills").mockResolvedValue({skills: [market], total: 1});
  vi.spyOn(api, "installSkillPackage").mockResolvedValue(installed);
  vi.spyOn(api, "installOnlineSkill").mockResolvedValue({
    ...installed,
    name: "translator",
    package_source: "hub:skillhub-cn:language:1.0",
  });
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});
it("finds English skills in Chinese, filters by status and keeps local queries private", async () => {
  await mount(["debug"]);
  expect(host.textContent).toContain("本地共 3 个");
  expect(host.textContent).toContain("翻译");
  await search("代码审查");
  expect(host.textContent).toContain("Review changes");
  expect(host.textContent).not.toContain("Troubleshoot");
  await search("REVIEW");
  expect(host.textContent).toContain("code-review");
  await search("");
  await act(async () => button("已停用").click());
  expect(host.textContent).toContain("Troubleshoot");
  expect(host.textContent).not.toContain("Review changes");
  expect(api.searchOnlineSkills).toHaveBeenCalledTimes(1);
});
it("installs local and remote skills and binds their returned names", async () => {
  await mount();
  await act(async () => button("安装并绑定").click());
  expect(api.installSkillPackage).toHaveBeenCalledWith("meeting");
  await act(async () => button("SkillHub 技能市场").click());
  await act(async () => button("安装并绑定").click());
  expect(api.installOnlineSkill).toHaveBeenCalledWith("language", "1.0");
  await act(async () => button("已绑定").click());
  expect(host.textContent).toContain("meeting-notes");
  expect(host.textContent).toContain("translator");
  expect(host.querySelectorAll("input:checked")).toHaveLength(2);
});
it("keeps local skills available without marketplace access and respects permissions", async () => {
  auth.permissions = [];
  vi.mocked(api.searchOnlineSkills).mockRejectedValue(new Error("offline"));
  await mount();
  expect(host.textContent).toContain("code-review");
  expect(button("安装并绑定").disabled).toBe(true);
  expect(host.querySelector('[role="alert"]')).toBeTruthy();
});
it("blocks installation at the binding limit", async () => {
  await mount(Array.from({length: 20}, (_, i) => String(i)));
  expect(button("安装并绑定").disabled).toBe(true);
});

it("expands only clipped descriptions without changing bindings", async () => {
  vi.spyOn(HTMLElement.prototype, "scrollHeight", "get").mockImplementation(function (this: HTMLElement) {
    return this.textContent === "Review changes" ? 60 : 0;
  });
  await mount();
  const toggles = host.querySelectorAll<HTMLButtonElement>(".skill-description button");
  expect(toggles).toHaveLength(1);
  const toggle = toggles[0];
  expect(toggle.getAttribute("aria-expanded")).toBe("false");
  await act(async () => toggle.click());
  expect(toggle.getAttribute("aria-expanded")).toBe("true");
  expect(host.querySelectorAll("input:checked")).toHaveLength(0);
  await act(async () => toggle.click());
  expect(toggle.getAttribute("aria-expanded")).toBe("false");
});

it("shows the rejected package reason in a message without binding the skill", async () => {
  const reason = "技能包里不允许可执行文件：scripts/business_query.py";
  vi.mocked(api.installOnlineSkill).mockRejectedValueOnce(new ApiError(reason, 422));
  await act(async () =>
    root.render(
      <UIApp>
        <Form initial={[]} />
      </UIApp>,
    ),
  );
  await act(async () => vi.advanceTimersByTimeAsync(300));
  await act(async () => button("SkillHub 技能市场").click());
  await act(async () => button("安装并绑定").click());
  expect(document.querySelector(".ui-toast-error")?.textContent).toContain(reason);
  expect(host.querySelector(".skill-picker [role=alert]")).toBeNull();
  expect(button("安装并绑定").disabled).toBe(false);
  expect(host.querySelectorAll("input:checked")).toHaveLength(0);
});
