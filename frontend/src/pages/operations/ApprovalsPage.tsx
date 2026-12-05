import {ApprovalPanel} from "../../features/approvals/ApprovalPanel";
import {useUi} from "../../stores/ui";

export function ApprovalsPage() {
  const handleError = useUi((state) => state.handle);
  return <ApprovalPanel onError={handleError} />;
}
