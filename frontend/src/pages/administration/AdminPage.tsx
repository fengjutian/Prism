import {AdminPanel} from "../../features/admin/AdminPanel";
import {useAuth} from "../../stores/auth";
import {useUi} from "../../stores/ui";

/** 平台超管控制台：跨租户看租户、成员、密钥与用量。 */
export function AdminPage() {
  const me = useAuth((state) => state.me);
  const handleError = useUi((state) => state.handle);
  return <AdminPanel me={me} onError={handleError} />;
}
