import {Tooltip} from "@prism/ui";
import {Handle, Position, type NodeProps} from "@prism/ui";
import {usePreferences} from "../../preferences/Preferences";
import {nodeTitle, PORT_FALSE, PORT_TRUE} from "./workflowGraph";

/**
 * 画布上的一个节点。
 *
 * **端口是这套图的语义核心。** DSL 里只有 `branch` 有条件出边（true / false），
 * 其它节点只有一条普通出边。所以：
 *
 * - `branch` 渲染**两个** source handle（true / false），分别标「是」「否」；
 * - 其它节点渲染**一个** source handle（id 固定为 `out`）。
 *
 * 后端 `dsl._validate_edges` 规定：只有 branch 能带条件端口，branch 的出边
 * 必须落在 then / else 上。端口画错，后端会 422——所以端口不能省。
 */
export default function WorkflowNodeCard({data, selected}: NodeProps) {
  const {t} = usePreferences();
  const {kind, spec} = data as {kind: string; spec: Record<string, unknown>};
  const isBranch = kind === "branch";
  const title = nodeTitle(kind, spec);

  return (
    <div className={`wf-node wf-node-${kind}${selected ? " is-selected" : ""}`}>
      <div className="wf-node-head">
        <span className="wf-node-kind">{kind}</span>
      </div>
      <Tooltip title={title}>
        <div className="wf-node-title">{title}</div>
      </Tooltip>

      <Handle type="target" position={Position.Left} id="in" className="wf-handle wf-handle-in" />

      {isBranch ? (
        <>
          <Handle type="source" position={Position.Right} id={PORT_TRUE} className="wf-handle wf-handle-true">
            <span className="wf-handle-label">{t("是")}</span>
          </Handle>
          <Handle
            type="source"
            position={Position.Right}
            id={PORT_FALSE}
            className="wf-handle wf-handle-false"
          >
            <span className="wf-handle-label">{t("否")}</span>
          </Handle>
        </>
      ) : (
        <Handle type="source" position={Position.Right} id="out" className="wf-handle" />
      )}
    </div>
  );
}
