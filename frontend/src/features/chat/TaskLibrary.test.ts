import {it, expect} from "vitest";
import {workflowFromTasks} from "./TaskLibrary";
import {assessmentFor} from "./taskState";

it("ties model reports to the matching checklist without reusing a stale report", () => {
  const prompt = {role: "user" as const, content: "test\n验收标准（逐项验证并提供依据）\n- 文件"};
  const answer = {role: "assistant" as const, content: "验收1：待确认，尚未读取"};
  const criteria = [{label: "文件"}];
  expect(assessmentFor([prompt, answer], criteria).get(0)).toContain("尚未读取");
  expect(assessmentFor([prompt, answer, prompt], criteria).size).toBe(0);
});

it("connects prompts in order and exposes the last output", () => {
  const spec = workflowFromTasks("agent", ["look up", "summarize", "deliver"]);
  expect(spec?.nodes[1].prompt).toContain("{{step1.text}}");
  expect(spec?.edges).toEqual([
    {from: "step1", to: "step2"},
    {from: "step2", to: "step3"},
  ]);
  expect(spec?.output.result).toBe("{{step3.text}}");
});
it("rejects unreviewable workflows", () => {
  expect(workflowFromTasks("a", ["{{input.secret}}"])).toBeNull();
  expect(workflowFromTasks("a", [" "])).toBeNull();
  expect(workflowFromTasks("a", Array(13).fill("test"))).toBeNull();
});
