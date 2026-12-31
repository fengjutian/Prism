import {useNavigate} from "react-router-dom";
import {ToolsPanel} from "../../features/tools/ToolsPanel";
import {ToolCatalogPanel} from "../../features/tools/ToolCatalogPanel";
import {useAuth} from "../../stores/auth";
import {useUi} from "../../stores/ui";
import {useWorkspace} from "../../stores/workspace";

export function ToolsPage({pluginsOnly = false}: {pluginsOnly?: boolean}) {
  const navigate = useNavigate();
  const agents = useWorkspace((state) => state.agents);
  const me = useAuth((state) => state.me);
  const handleError = useUi((state) => state.handle);
  if (pluginsOnly) {
    return (
      <ToolsPanel
        agents={agents}
        me={me}
        onError={handleError}
        onOpenApp={(app) =>
          navigate(`/plugin-app/${encodeURIComponent(app.plugin)}/${encodeURIComponent(app.id)}`)
        }
      />
    );
  }
  return (
    <>
      <ToolsPanel agents={agents} me={me} onError={handleError} />
      {me?.permissions.includes("read") && (
        <ToolCatalogPanel
          agents={agents}
          canManage={me.permissions.includes("write:policy")}
          canApply={me.permissions.includes("write:agents")}
        />
      )}
    </>
  );
}
