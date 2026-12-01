import { describe, expect, it } from "vitest";
import { shortId, time } from "./format";

describe("format", () => {
  it("keeps short ids untouched", () => {
    expect(shortId("abc-123")).toBe("abc-123");
  });

  it("truncates long ids with an ellipsis", () => {
    expect(shortId("0123456789abcdef")).toBe("0123456789abcd…");
  });

  it("formats ISO timestamps with the requested locale", () => {
    const iso = new Date(2026, 11, 1, 9, 30).toISOString();
    expect(time(iso, "en-US")).toContain("2026");
    expect(time(iso, "zh-CN")).toContain("2026");
  });
});
