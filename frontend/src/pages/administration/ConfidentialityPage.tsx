import {ConfidentialityPanel} from "../../features/confidentiality/ConfidentialityPanel";
import {useAuth} from "../../stores/auth";
import {useUi} from "../../stores/ui";

/** 数据分级：开关、默认级别、级别定义与外发矩阵。修改需要 write:policy。 */
export function ConfidentialityPage() {
  const me = useAuth((state) => state.me);
  const handleError = useUi((state) => state.handle);
  return (
    <ConfidentialityPanel
      canManage={me?.permissions.includes("write:policy") ?? false}
      onError={handleError}
    />
  );
}
