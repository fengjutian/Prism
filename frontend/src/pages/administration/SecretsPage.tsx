import {SecretsPanel} from "../../features/secrets/SecretsPanel";
import {useAuth} from "../../stores/auth";
import {useUi} from "../../stores/ui";

export function SecretsPage() {
  const me = useAuth((state) => state.me);
  const handleError = useUi((state) => state.handle);
  return (
    <SecretsPanel canManage={me?.permissions.includes("write:secrets") ?? false} onError={handleError} />
  );
}
