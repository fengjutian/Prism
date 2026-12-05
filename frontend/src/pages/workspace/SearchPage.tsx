import {useNavigate} from "react-router-dom";
import {SearchPanel} from "../../features/search/SearchPanel";
import type {SearchHit} from "../../api";
import {usePreferences} from "../../preferences/Preferences";
import {useChat} from "../../stores/chat";
import {useUi} from "../../stores/ui";
import {useWorkspace} from "../../stores/workspace";
import {api} from "../../api";

export function SearchPage() {
  const {t} = usePreferences();
  const navigate = useNavigate();
  const handleError = useUi((state) => state.handle);

  /** 搜索结果落到各自的路由 + query 参数，刷新/收藏都能复现。 */
  async function open(hit: SearchHit) {
    if (hit.kind === "artifact") {
      navigate(`/artifacts?focus=${encodeURIComponent(hit.id)}`);
      return;
    }
    if (hit.kind === "memory") {
      navigate(`/memory?focus=${encodeURIComponent(hit.id)}`);
      return;
    }
    if (hit.kind === "document" && hit.knowledge_base_id) {
      const params = new URLSearchParams({base: hit.knowledge_base_id, doc: hit.id, q: hit.excerpt});
      navigate(`/knowledge?${params.toString()}`);
      return;
    }
    if (!hit.agent_id) return;
    if (useChat.getState().busy) throw new Error(t("请等当前回复结束后再打开搜索结果。"));
    try {
      const [targetAgent, targetConversation] = await Promise.all([
        api.agent(hit.agent_id),
        hit.conversation_id ? api.conversation(hit.conversation_id) : null,
      ]);
      useWorkspace.getState().upsert(targetAgent);
      useWorkspace.getState().setActive(targetAgent.id);
      await useChat.getState().load(targetAgent.id, targetConversation);
      navigate("/chat");
    } catch (error) {
      handleError(error);
    }
  }

  return <SearchPanel onOpen={open} onError={handleError} />;
}
