import {BrowserSessionsPanel} from "../../features/browser/BrowserSessionsPanel";
import {useUi} from "../../stores/ui";

export function BrowserPage() {
  const handleError = useUi((state) => state.handle);
  return <BrowserSessionsPanel onError={handleError} />;
}
