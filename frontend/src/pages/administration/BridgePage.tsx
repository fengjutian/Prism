import {BridgePanel} from "../../features/bridge/BridgePanel";
import {useAuth} from "../../stores/auth";
import {useUi} from "../../stores/ui";

/** 实例互联：配对另一台实例，把对端 Agent / 审批接到本机来用。 */
export function BridgePage() {
  const me = useAuth((state) => state.me);
  const handleError = useUi((state) => state.handle);
  // 建连/断开是凭据级动作：后端要求 write:keys（只有 admin 有）。
  return <BridgePanel canManage={me?.permissions.includes("write:keys") ?? false} onError={handleError} />;
}
