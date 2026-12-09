import {describe, expect, it} from "vitest";
import {diceAvatarDataUri} from "./diceAvatarCore";

function decode(dataUri: string): string {
  // data:image/svg+xml;charset=utf-8,<percent-encoded>
  const comma = dataUri.indexOf(",");
  return decodeURIComponent(dataUri.slice(comma + 1));
}

describe("diceAvatarDataUri", () => {
  it("同一个 seed 永远得到同一张头像", () => {
    expect(diceAvatarDataUri("agent-1")).toBe(diceAvatarDataUri("agent-1"));
  });

  it("不同 seed 得到不同头像", () => {
    expect(diceAvatarDataUri("agent-1")).not.toBe(diceAvatarDataUri("agent-2"));
  });

  it("默认渲染 agent 风格", () => {
    expect(diceAvatarDataUri("same-seed")).toBe(diceAvatarDataUri("same-seed", "agent"));
  });

  it("输出是合法的 SVG data URI", () => {
    const uri = diceAvatarDataUri("agent-1");
    expect(uri.startsWith("data:image/svg+xml")).toBe(true);
    const svg = decode(uri);
    expect(svg.startsWith("<svg")).toBe(true);
    expect(svg.endsWith("</svg>")).toBe(true);
  });

  it("SVG 里不含可执行脚本 —— seed 再恶意也进不来", () => {
    const svg = decode(diceAvatarDataUri('<script>alert(1)</script>"onload="x'));
    expect(svg).not.toContain("<script");
    expect(svg).not.toContain("onload=");
  });

  it("空 seed 也能出图，不会抛错", () => {
    expect(diceAvatarDataUri("")).toContain("data:image/svg+xml");
  });
});
