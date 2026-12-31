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
