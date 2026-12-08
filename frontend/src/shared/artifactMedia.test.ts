import {describe, expect, it} from "vitest";
import {artifactFilename, isImageArtifact} from "./artifactMedia";

describe("产物路径判断", () => {
  it("只把位图当成可内联预览的图片", () => {
    expect(isImageArtifact("screenshots/octop-1.png")).toBe(true);
    expect(isImageArtifact("a/b/photo.JPEG")).toBe(true);
    expect(isImageArtifact("logo.webp")).toBe(true);
    expect(isImageArtifact("report.docx")).toBe(false);
    expect(isImageArtifact("chart.svg")).toBe(false);
    expect(isImageArtifact("no-extension")).toBe(false);
    expect(isImageArtifact("dir.with.dot/readme")).toBe(false);
  });

  it("取文件名时兼容反斜杠路径", () => {
    expect(artifactFilename("screenshots\\octop-1.png")).toBe("octop-1.png");
    expect(artifactFilename("octop-1.png")).toBe("octop-1.png");
  });
});
