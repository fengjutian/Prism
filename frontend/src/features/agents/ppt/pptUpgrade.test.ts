import {describe, expect, it} from "vitest";
import {planPptUpgrade} from "./pptUpgrade";

const active = (name: string) => ({name, allowed: true, enabled: true});

describe("PPT capability upgrade", () => {
  it("offers local tools on old servers and preserves custom bindings", () => {
    const bound = ["custom", "office.exec", "media.generate_image", "send_file_to_user"];
    const tools = ["custom", "send_file_to_user", "ppt.create", "ppt.read"].map(active);
    const plan = planPptUpgrade(bound, tools, []);
    expect(plan.canApply).toBe(true);
    expect(plan.remove).toEqual(["office.exec", "media.generate_image"]);
    expect(plan.next).toEqual(["custom", "send_file_to_user", "ppt.create", "ppt.read"]);
    expect(bound).toHaveLength(4);
    expect(planPptUpgrade(plan.next, tools, []).canApply).toBe(false);
  });
  it("excludes denied, blocked, disabled and dependency-limited tools", () => {
    const plan = planPptUpgrade(
      ["ppt.create"],
      [
        active("ppt.create"),
        {...active("ppt.review"), allowed: false},
        {...active("ppt.read"), policy_blocked: true},
        {...active("ppt.chart"), enabled: false},
        {...active("ppt.redesign"), missing_dependencies: ["python-pptx"]},
      ],
      [],
    );
    expect(plan.blocked).toHaveLength(4);
    expect(plan.canApply).toBe(false);
    expect(plan.next).toEqual(["ppt.create"]);
  });
  it("never restricts all-tools mode or widens an unavailable restricted scope", () => {
    expect(planPptUpgrade([], [active("ppt.read")], []).canApply).toBe(false);
    expect(planPptUpgrade(["office.exec"], [], []).canApply).toBe(false);
    expect(planPptUpgrade(["missing"], [active("ppt.read")], []).canApply).toBe(false);
  });
  it("allows more than 50 bindings and ignores unrelated tools from the template", () => {
    const names = Array.from({length: 50}, (_, i) => "custom" + i);
    const plan = planPptUpgrade(names, [...names, "ppt.fresh", "shell.exec"].map(active), [
      "ppt.fresh",
      "shell.exec",
    ]);
    expect(plan.add).toEqual(["ppt.fresh"]);
    expect(plan.next).toHaveLength(51);
    expect(plan.canApply).toBe(true);
  });
});
