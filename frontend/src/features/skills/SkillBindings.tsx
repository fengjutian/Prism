import {useState} from "react";
import {Alert, Button, Checkbox, Space, Typography} from "../../shared/ui/kit";
import {api} from "../../api";
import {usePreferences} from "../../preferences/Preferences";
import type {Agent, Skill} from "../../types";

const MAX_BINDINGS = 20;

export function SkillBindings({
  agent,
  skills,
  canBind,
  onUpdated,
  onError,
}: {
  agent: Agent;
  skills: Skill[];
  canBind: boolean;
  onUpdated: (agent: Agent) => void;
  onError: (error: unknown) => void;
}) {
  const {t} = usePreferences();
  const [selected, setSelected] = useState(agent.skill_names);
  const [saved, setSaved] = useState(false);
  const [busy, setBusy] = useState(false);
  const available = new Map(skills.map((skill) => [skill.name, skill]));
  const names = [...new Set([...skills.map((skill) => skill.name), ...selected])];
  const dirty =
    agent.skill_names.length !== selected.length ||
    agent.skill_names.some((name) => !selected.includes(name));

  async function save() {
    if (!canBind || !dirty || busy || selected.length > MAX_BINDINGS) return;
    setBusy(true);
    try {
      const updated = await api.setAgentSkills(agent.id, selected);
      setSelected(updated.skill_names);
      onUpdated(updated);
      setSaved(true);
    } catch (error) {
      onError(error);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="skill-bindings">
      <fieldset disabled={!canBind || busy} className="skill-bindings-fieldset">
        <legend>{t("选择要绑定的技能")}</legend>
        {names.length === 0 ? (
          <Typography.Text type="secondary">{t("还没有技能。")}</Typography.Text>
        ) : (
          <Space direction="vertical" size={2} style={{width: "100%"}}>
            {names.map((name) => {
              const checked = selected.includes(name);
              const skill = available.get(name);
              return (
                <Checkbox
                  key={name}
                  checked={checked}
                  className="skill-option"
                  disabled={!checked && (!skill || selected.length >= MAX_BINDINGS)}
                  onChange={(event) => {
                    const bind = event.target.checked;
                    setSaved(false);
                    setSelected((current) =>
                      bind ? [...current, name] : current.filter((item) => item !== name),
                    );
                  }}
                >
                  <span className="skill-option-name">{name}</span>
                  {!skill && <Typography.Text type="secondary"> · {t("技能不可用")}</Typography.Text>}
                  {skill && !skill.enabled && (
                    <Typography.Text type="secondary"> · {t("已停用")}</Typography.Text>
                  )}
                </Checkbox>
              );
            })}
          </Space>
        )}
      </fieldset>
      <div className="skill-bindings-actions">
        <Typography.Text type="secondary">
          {t("已选择 {0}/{1} 个技能", selected.length, MAX_BINDINGS)}
        </Typography.Text>
        {canBind ? (
          <Button
            type="primary"
            loading={busy}
            disabled={!dirty || selected.length > MAX_BINDINGS}
            onClick={() => void save()}
          >
            {t("保存技能绑定")}
          </Button>
        ) : (
          <Typography.Text type="secondary">{t("当前角色只能查看技能绑定。")}</Typography.Text>
        )}
      </div>
      {saved && <Alert type="success" showIcon message={t("技能绑定已保存。")} />}
    </div>
  );
}
