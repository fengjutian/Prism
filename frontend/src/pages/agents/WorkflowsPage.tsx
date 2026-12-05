import {WorkflowsPanel} from "../../features/workflows/WorkflowsPanel";
import {useUi} from "../../stores/ui";
import {useWorkspace} from "../../stores/workspace";

/** 工作流编排：定义是声明、执行是实例。画布留到有非开发者要用时再做。 */
export function WorkflowsPage() {
  const agents = useWorkspace((state) => state.agents);
  const handleError = useUi((state) => state.handle);
  return <WorkflowsPanel agents={agents} onError={handleError} />;
}
