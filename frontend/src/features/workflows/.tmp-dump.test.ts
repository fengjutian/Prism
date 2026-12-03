/**
 * 临时用例：把画布转换层的真实产物落盘，供后端一致性测试使用。
 *
 * 存在的理由：后端 `backend/tests/test_workflow_canvas_spec.py` 里那份 spec
 * 必须是**前端的真实产物**，不是手抄的——手抄等于让前后端各自证明自己，
 * 改了前端而忘了改后端，那条测试照样绿。
 *
 * 所以后端测试读这个文件，文件由本用例生成。
 * 跑法：`npx vitest run src/features/workflows/.tmp-dump.test.ts`
 */
import {it} from "vitest";
import {writeFileSync} from "node:fs";
import {specToGraph, graphToSpec} from "./workflowGraph";

const CANVAS_SPEC = {
  name: "画布往返一致性",
  nodes: [
    {id:"draft",kind:"agent",agent:"writer",prompt:"写 {{input.topic}}",position:{x:10,y:20}},
    {id:"gate",kind:"branch",when:"{{draft.text}} != ''"},
    {id:"yes",kind:"noop"},
    {id:"no",kind:"noop"},
    {id:"done",kind:"approval",ask:"发布？"},
  ],
  edges: [
    {from:"draft",to:"gate"},
    {from:"gate",to:"yes",port:"true"},
    {from:"gate",to:"no",port:"false"},
    {from:"yes",to:"done"},
    {from:"no",to:"done"},
  ],
  output:{body:"{{draft.text}}"},
};

it("dump canvas spec",()=>{
  const back = graphToSpec(specToGraph(CANVAS_SPEC), CANVAS_SPEC.name, CANVAS_SPEC.output);
  writeFileSync(".tmp-canvas-spec.json", JSON.stringify(back, null, 2), "utf-8");
});
