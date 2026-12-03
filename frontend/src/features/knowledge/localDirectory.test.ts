import {describe,expect,it} from "vitest";
import {localKnowledgeFilename} from "./localDirectory";

describe("localKnowledgeFilename",()=>{
  it("保留相对目录信息并转换为安全显示名",()=>{
    expect(localKnowledgeFilename("guides/install/readme.md"))
      .toBe("guides__install__readme.md");
  });

  it("截断长路径时保留扩展名",()=>{
    const result=localKnowledgeFilename(`${"deep/".repeat(50)}manual.pdf`);
    expect(result.length).toBe(200);
    expect(result.endsWith(".pdf")).toBe(true);
  });
});
