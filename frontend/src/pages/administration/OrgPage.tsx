import {OrganizationPanel} from "../../features/organization/OrganizationPanel";
import {useAuth} from "../../stores/auth";
import {useUi} from "../../stores/ui";
import {useWorkspace} from "../../stores/workspace";

export function OrgPage() {
  const me = useAuth((state) => state.me);
  const handleError = useUi((state) => state.handle);
  const reload = useWorkspace((state) => state.load);
  return <OrganizationPanel me={me} onError={handleError} onRestored={() => void reload()} />;
}
