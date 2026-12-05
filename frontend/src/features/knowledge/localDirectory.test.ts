import {describe, expect, it} from "vitest";
import {localKnowledgeDestination} from "./localDirectory";

describe("localKnowledgeDestination", () => {
  it("分别保留文件名和相对目录", () => {
    expect(localKnowledgeDestination("guides/install/readme.md", "team")).toEqual({
      filename: "readme.md",
      folderPath: "team/guides/install",
    });
  });

  it("截断过长的文件名并保留扩展名与目录", () => {
    const result = localKnowledgeDestination(`guides/${"a".repeat(210)}.pdf`);
    expect(result.filename.length).toBe(200);
    expect(result.filename.endsWith(".pdf")).toBe(true);
    expect(result.folderPath).toBe("guides");
  });
});
