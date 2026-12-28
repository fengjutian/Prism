import {expect, it} from "vitest";
import type {Agent} from "../../../types";
import {routeDraft} from "./SmartTask";

it("routes complex research to a visible specialist and an enabled stronger model", () => {
  const agents = [
    {id: "a", name: "通用"},
    {id: "eval", name: "调研", is_eval: true},
    {id: "research", name: "调研专家"},
  ] as Agent[];
  const route = routeDraft("搜索资料，然后生成报告", agents, ["flash", "reason-pro"], "a");
  expect(route.depth).toBe("复杂");
  expect(route.expert?.id).toBe("research");
  expect(route.model).toBe("reason-pro");
});
it("keeps the current specialist on ties and does not invent models", () => {
  const agents = [
    {id: "b", name: "开发"},
    {id: "a", name: "开发"},
  ] as Agent[];
  expect(routeDraft("开发", agents, [], "a").expert?.id).toBe("a");
  expect(routeDraft("你好", agents, [], "a").model).toBeUndefined();
  expect(routeDraft("你好", agents, ["mini"], "a").model).toBe("mini");
});
