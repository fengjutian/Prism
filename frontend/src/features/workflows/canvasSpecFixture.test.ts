/**
 * 生成画布转换层的**真实产物**，供后端一致性测试使用。
 *
 * **为什么要生成而不是手抄。** 后端 `backend/tests/workflows/test_workflow_canvas_spec.py`
 * 验的是「后端对同一份定义的理解」和前端一致。手抄一份就等于让前后端各自
 * 证明自己：改了前端而忘了改后端，那条测试照样绿。
 *
 * 所以后端读这个 fixture 文件，文件由本用例生成。
 * 跑法：`npx vitest run src/features/workflows/canvasSpecFixture.test.ts`
 *
 * **改了 `workflowGraph.ts` 就要重跑本用例**并提交新的 fixture——
 * CI 里的后端测试会拿新代码生成的结果去比对。
 */
import {it, expect} from "vitest";
// 这个文件只在 vitest（node 环境）里跑，不进浏览器构建。
// 前端刻意不装 @types/node（浏览器项目装它容易让 DOM 类型被 node 类型污染），
// 所以这里按需声明这一个模块，而不是给整个项目加 @types/node。
// @ts-expect-error - node:fs 的类型见上方说明
import {mkdirSync, writeFileSync} from "node:fs";
import {specToGraph, graphToSpec} from "./workflowGraph";

const CANVAS_SPEC = {
  name: "画布往返一致性",
  nodes: [
    {id: "draft", kind: "agent", agent: "writer", prompt: "写 {{input.topic}}", position: {x: 10, y: 20}},
    {id: "gate", kind: "branch", when: "{{draft.text}} != ''"},
    {id: "yes", kind: "noop"},
    {id: "no", kind: "noop"},
    {id: "done", kind: "approval", ask: "发布？"},
  ],
  edges: [
    {from: "draft", to: "gate"},
    {from: "gate", to: "yes", port: "true"},
    {from: "gate", to: "no", port: "false"},
    {from: "yes", to: "done"},
    {from: "no", to: "done"},
  ],
  output: {body: "{{draft.text}}"},
};

it("生成画布 spec fixture", () => {
  const back = graphToSpec(specToGraph(CANVAS_SPEC), CANVAS_SPEC.name, CANVAS_SPEC.output);
  mkdirSync("tests/fixtures", {recursive: true});
  writeFileSync("tests/fixtures/canvas-spec.fixture.json", JSON.stringify(back, null, 2), "utf-8");
  // 顺带确认产物形状没跑偏：糖形态 + 坐标，后端要能原样接受。
  expect(back.nodes).toHaveLength(5);
  const nodes = back.nodes as Record<string, unknown>[];
  expect(nodes[0].next).toBe("gate");
  expect(nodes[1].then).toBe("yes");
  expect(nodes[1].else).toBe("no");
});
