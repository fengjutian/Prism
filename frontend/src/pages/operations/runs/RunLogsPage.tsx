import {Card} from "@prism/ui";
import {useSearchParams} from "react-router-dom";
import {RunLogsPanel} from "../../../features/runs/RunLogsPanel";

export default function RunLogsPage() {
  const [params] = useSearchParams();
  const initialId = params.get("id") ?? "";
  return (
    <div className="workspace-page run-logs-page">
      <Card className="run-logs-card">
        <RunLogsPanel key={initialId} initialId={initialId} heading />
      </Card>
    </div>
  );
}
