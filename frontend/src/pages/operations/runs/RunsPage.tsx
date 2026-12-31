import {useNavigate} from "react-router-dom";
import {api} from "../../../api";
import {useChat} from "../../../stores/chat";
import {usePreferences} from "../../../preferences/Preferences";
import {RunsPanel} from "../../../features/runs/RunsPanel";
import {useUi} from "../../../stores/ui";
import {useWorkspace} from "../../../stores/workspace";

export function RunsPage() {
  const agents = useWorkspace((state) => state.agents);
  const handleError = useUi((state) => state.handle);
  const navigate = useNavigate();
  const {t} = usePreferences();
  async function openBranch(id: string) {
    const conversation = await api.conversation(id);
    const agent = await api.agent(conversation.agent_id);
    if (useChat.getState().busy) throw new Error(t("请等当前回复结束后再打开分支。"));
    useWorkspace.getState().upsert(agent);
    useWorkspace.getState().setActive(agent.id);
    await useChat.getState().load(agent.id, conversation);
    navigate("/chat");
  }
  return <RunsPanel onBranch={openBranch} agents={agents} onError={handleError} />;
}
