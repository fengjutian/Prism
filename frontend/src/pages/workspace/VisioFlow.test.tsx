import {renderToStaticMarkup} from "react-dom/server";
import {it, expect} from "vitest";
import {VisioFlow} from "./VisioFlow";

it("keeps swimlanes, branches and return arrows visible at the selected zoom", () => {
  const flow = {
    lanes: ["员工", "主管"],
    nodes: [
      {id: "a", lane: 1, text: "提交"},
      {id: "b", lane: 2, text: "审批", kind: "decision"},
    ],
    edges: [
      {from: "a", to: "b"},
      {from: "b", to: "a", label: "退回"},
    ],
  };
  const html = renderToStaticMarkup(<VisioFlow flow={flow} zoom={150} name="flow.vsdx" />);
  for (const label of ["员工", "主管", "审批", "退回"]) expect(html).toContain(label);
  expect(html.match(/marker-end=/g)).toHaveLength(2);
  expect(html).toContain('width="150%"');
});

it("separates approval branches, wraps decisions and draws lane boundaries", () => {
  const flow = {
    lanes: ["员工", "主管", "经理", "人事"],
    nodes: [
      {id: "a", lane: 1, text: "修改申请"},
      {id: "b", lane: 2, text: "请假时间是否超过三天", kind: "decision"},
      {id: "c", lane: 3, text: "经理审批"},
      {id: "d", lane: 4, text: "备案"},
    ],
    edges: [
      {from: "b", to: "c", label: "超过三天"},
      {from: "b", to: "d", label: "三天以内"},
      {from: "c", to: "a", label: "驳回"},
    ],
  };
  const doc = new DOMParser().parseFromString(
    renderToStaticMarkup(<VisioFlow flow={flow} zoom={100} name="leave.vsdx" />),
    "image/svg+xml",
  );
  expect(doc.querySelectorAll('rect[stroke="var(--line)"]')).toHaveLength(4);
  expect(doc.querySelectorAll("tspan")).toHaveLength(5);
  const labels = Array.from(doc.querySelectorAll('text[paint-order="stroke"]'));
  expect(new Set(labels.map((l) => `${l.getAttribute("x")},${l.getAttribute("y")}`)).size).toBe(3);
  expect(doc.querySelectorAll("path[stroke-dasharray]")).toHaveLength(1);
});
