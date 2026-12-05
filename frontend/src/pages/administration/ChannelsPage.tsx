import {ChannelsPanel} from "../../features/channels/ChannelsPanel";
import {useAuth} from "../../stores/auth";
import {useUi} from "../../stores/ui";
import {useWorkspace} from "../../stores/workspace";

/** 多渠道网关：配置钉钉 / 企业微信 / 微信公众号，复制回调地址到平台后台。 */
export function ChannelsPage() {
  const agents = useWorkspace((state) => state.agents);
  const me = useAuth((state) => state.me);
  const handleError = useUi((state) => state.handle);
  return (
    <ChannelsPanel
      agents={agents}
      canManage={me?.permissions.includes("write:agents") ?? false}
      onError={handleError}
    />
  );
}
