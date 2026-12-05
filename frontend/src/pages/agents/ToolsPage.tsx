import {ToolsPanel} from "../../features/tools/ToolsPanel";
import {useAuth} from "../../stores/auth";
import {useUi} from "../../stores/ui";
import {useWorkspace} from "../../stores/workspace";

export function ToolsPage() {
  const agents = useWorkspace((state) => state.agents);
  const me = useAuth((state) => state.me);
  const handleError = useUi((state) => state.handle);
  return <ToolsPanel agents={agents} me={me} onError={handleError} />;
}
