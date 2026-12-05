import {CronPanel} from "../../features/cron/CronPanel";
import {useUi} from "../../stores/ui";
import {useWorkspace} from "../../stores/workspace";

export function CronPage() {
  const agents = useWorkspace((state) => state.agents);
  const handleError = useUi((state) => state.handle);
  return <CronPanel agents={agents} onError={handleError} />;
}
