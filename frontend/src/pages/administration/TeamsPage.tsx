import {TeamsPanel} from "../../features/teams/TeamsPanel";
import {useAuth} from "../../stores/auth";
import {useUi} from "../../stores/ui";
import {useWorkspace} from "../../stores/workspace";

export function TeamsPage() {
  const agents = useWorkspace((state) => state.agents);
  const me = useAuth((state) => state.me);
  const handleError = useUi((state) => state.handle);
  return (
    <TeamsPanel
      agents={agents}
      canManage={me?.permissions.includes("write:agents") ?? false}
      onError={handleError}
    />
  );
}
