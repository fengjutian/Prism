import {AgentStudio} from "../../features/studio/AgentStudio";

/** Agent Studio 的页面外壳：内容组件保持无路由依赖，便于单测直接渲染。 */
export function StudioPage() {
  return <AgentStudio />;
}
