import {SkillsPanel} from "../../features/skills/SkillsPanel";
import {useAuth} from "../../stores/auth";
import {useUi} from "../../stores/ui";
import {useWorkspace} from "../../stores/workspace";

export function SkillsPage() {
  const handleError = useUi((state) => state.handle);
  const me = useAuth((state) => state.me);
  const upsert = useWorkspace((state) => state.upsert);
  return (
    <SkillsPanel
      canManage={me?.permissions.includes("write:skills") ?? false}
      canBind={me?.permissions.includes("write:agents") ?? false}
      onAgentUpdated={upsert}
      onError={handleError}
    />
  );
}
