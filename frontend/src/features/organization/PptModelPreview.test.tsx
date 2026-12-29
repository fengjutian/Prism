import {renderToStaticMarkup} from "react-dom/server";
import {expect, it, vi} from "vitest";
import {PptModelPreview} from "./PptModelPreview";

vi.mock("../../preferences/Preferences", () => ({
  usePreferences: () => ({t: (key: string) => key}),
}));

it.each([
  ["image", "AI 生图服务", "生成无文字插图"],
  ["review", "独立视觉评审模型", "检查层级、对齐与可读性"],
] as const)("renders the read-only %s preview", (kind, title, step) => {
  const html = renderToStaticMarkup(<PptModelPreview kind={kind} />);
  expect(html).toContain(title);
  expect(html).toContain(step);
  expect(html).toContain("仅预览");
  expect(html).toContain("disabled");
  expect(html).not.toContain('type="password"');
});
