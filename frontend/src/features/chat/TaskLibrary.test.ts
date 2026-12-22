import {it, expect} from "vitest";
import {workflowFromTasks} from "./TaskLibrary";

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
