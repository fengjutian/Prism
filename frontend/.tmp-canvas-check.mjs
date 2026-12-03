/**
 * 临时脚本：把画布转换层产出的 spec 落盘，供后端测试比对前后端一致性。
 * 用完即删（.tmp-*.py 已被 .gitignore 覆盖，这里的 .mjs 同理不入库）。
 */
import {writeFileSync} from "node:fs";
import {specToGraph, graphToSpec} from "../src/features/workflows/workflowGraph";

const original = {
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

const back = graphToSpec(specToGraph(original), "画布往返一致性", original.output);
writeFileSync(".tmp-canvas-spec.json", JSON.stringify(back, null, 2), "utf-8");
console.log("written");
