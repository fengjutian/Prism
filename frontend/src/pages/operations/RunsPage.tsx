import {RunsPanel} from "../../features/runs/RunsPanel";
import {useUi} from "../../stores/ui";
import {useWorkspace} from "../../stores/workspace";

export function RunsPage() {
  const agents = useWorkspace((state) => state.agents);
  const handleError = useUi((state) => state.handle);
  return <RunsPanel agents={agents} onError={handleError} />;
}
