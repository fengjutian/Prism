import {Checkbox as ShadCheckbox, RadioGroup, RadioGroupItem} from "@ui/shadcn";
import type {Dispatch, SetStateAction} from "react";
import {usePreferences} from "../../../preferences/Preferences";

export function KnowledgeAgentAccess({
  busy,
  restrictAgents,
  setRestrictAgents,
  agentOptions,
  allowedAgentIds,
  setAllowedAgentIds,
}: {
  busy: boolean;
  restrictAgents: boolean;
  setRestrictAgents: (restricted: boolean) => void;
  agentOptions: {id: string; name: string}[];
  allowedAgentIds: string[];
  setAllowedAgentIds: Dispatch<SetStateAction<string[]>>;
}) {
  const {t} = usePreferences();
  return (
    <fieldset className="knowledge-access" disabled={busy}>
      <legend>{t("可检索的 Agent")}</legend>
      <small className="muted">
        {t("这里控制哪些 Agent 可检索此库。成员能否查看文档由知识库访问权限决定。")}
      </small>
      <RadioGroup
        aria-label={t("可检索的 Agent")}
        disabled={busy}
        value={restrictAgents ? "restricted" : "all"}
        onValueChange={(value) => setRestrictAgents(value === "restricted")}
      >
        <label>
          <RadioGroupItem value="all" />
          {t("所有 Agent")}
        </label>
        <label>
          <RadioGroupItem value="restricted" />
          {t("仅指定 Agent")}
        </label>
      </RadioGroup>
      {restrictAgents && (
        <div className="knowledge-agent-options">
          {agentOptions.map(({id, name}) => {
            const checked = allowedAgentIds.includes(id);
            return (
              <label key={id}>
                <ShadCheckbox
                  checked={checked}
                  disabled={busy || (!checked && allowedAgentIds.length >= 50)}
                  onCheckedChange={(next) =>
                    setAllowedAgentIds((ids) => (next ? [...ids, id] : ids.filter((item) => item !== id)))
                  }
                />
                {name}
              </label>
            );
          })}
          {!allowedAgentIds.length && <small>{t("请选择至少一个 Agent。")}</small>}
          {allowedAgentIds.length >= 50 && <small>{t("最多可选择 50 个 Agent。")}</small>}
        </div>
      )}
    </fieldset>
  );
}
