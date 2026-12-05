import {UsagePanel} from "../../features/usage/UsagePanel";
import {useUi} from "../../stores/ui";

export function UsagePage() {
  const handleError = useUi((state) => state.handle);
  return <UsagePanel onError={handleError} />;
}
