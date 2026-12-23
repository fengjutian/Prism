import {GuardrailsPanel} from "../../features/guardrails/GuardrailsPanel";
import {useAuth} from "../../stores/auth";
import {useUi} from "../../stores/ui";

/** 内容审核：策略与命中事件。编辑需要 write:policy。 */
export function GuardrailsPage() {
  const me = useAuth((state) => state.me);
  const handleError = useUi((state) => state.handle);
  return (
    <GuardrailsPanel
      canManage={me?.permissions.includes("write:policy") ?? false}
      canScope={me?.permissions.includes("write:agents") ?? false}
      onError={handleError}
    />
  );
}
