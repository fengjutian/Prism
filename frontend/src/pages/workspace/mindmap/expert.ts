import {api} from "../../../api";
import {useWorkspace} from "../../../stores/workspace";
import type {Agent} from "../../../types";

export function mindMapExpert(agents: Agent[]) {
  return agents.find(
    (a) =>
      a.skill_names?.includes("mindmap-authoring") || ["思维导图专家", "Mind Map Expert"].includes(a.name),
  );
}
export async function installExpert(language: string) {
  const {agent} = await api.instantiateAgentTemplate("mindmap-expert", {
    locale: language === "en" ? "en" : "zh",
  });
  useWorkspace.getState().upsert(agent);
  return agent;
}
