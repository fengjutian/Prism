import {useState} from "react";
import {Alert, Button, Inline, Text} from "@prism/ui";
import {api} from "../../api";
import {usePreferences} from "../../preferences/Preferences";
import {planPptUpgrade} from "./pptUpgrade";

interface Props {
  agentId: string;
  bound: string[];
  prompt: string;
  disabled: boolean;
  onTools: (names: string[]) => void;
  onPrompt: (prompt: string) => void;
  onError: (error: unknown) => void;
}

export function PptCapabilityPanel({agentId, bound, prompt, disabled, onTools, onPrompt, onError}: Props) {
  const {t} = usePreferences();
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<{
    tools: Awaited<ReturnType<typeof api.agentTools>>["items"];
    template: Awaited<ReturnType<typeof api.agentTemplate>>;
  }>();
  async function check() {
    setBusy(true);
    try {
      const [page, template] = await Promise.all([
        api.agentTools(agentId),
        api.agentTemplate("deck-builder", "zh"),
      ]);
      if (page.items.length !== page.total) {
        throw new Error(t("工具列表不完整，请重试。"));
      }
      setResult({tools: page.items, template});
    } catch (error) {
      setResult(undefined);
      onError(error);
    } finally {
      setBusy(false);
    }
  }
  const plan = result && planPptUpgrade(bound, result.tools, result.template.bundled_tools ?? []);
  const latest = result?.template.bundled_tools?.includes("ppt.redesign");
  return (
    <section>
      <Inline wrap>
        <Button size="small" loading={busy} disabled={disabled} onClick={() => void check()}>
          {t("检查 PPT 能力")}
        </Button>
        <Text type="secondary">{t("检查本地制图、改稿、版本恢复和 AI 配图工具。")}</Text>
      </Inline>
      {plan && result && (
        <Alert
          type={plan.absent.length || plan.blocked.length || !latest ? "warning" : "info"}
          message={t("已启用且获准使用的工具共 {0} 个", String(plan.available.length))}
          description={
            <div>
              {plan.absent.length > 0 && <p>{t("未注册：{0}", plan.absent.join("、"))}</p>}
              {plan.blocked.length > 0 && (
                <p>{t("未启用、未授权或缺少依赖：{0}", plan.blocked.join("、"))}</p>
              )}
              {!latest && <p>{t("当前服务仍在使用旧版 PPT 模板。请更新并重启后端后重新检查。")}</p>}
              {plan.add.length > 0 && <p>{t("可补齐：{0}", plan.add.join("、"))}</p>}
              {plan.missingCustom.length > 0 && (
                <p>{t("请先处理未注册的自定义工具：{0}", plan.missingCustom.join("、"))}</p>
              )}
              {plan.next.length > 50 && <p>{t("合并后超过 50 个工具，请先精简绑定。")}</p>}
              {plan.canApply && plan.remove.length > 0 && (
                <p>{t("补齐时将移除未注册的可选工具：{0}", plan.remove.join("、"))}</p>
              )}
              <Inline wrap>
                {plan.canApply && (
                  <Button disabled={busy || disabled} size="small" onClick={() => onTools(plan.next)}>
                    {t("补齐工具到草稿")}
                  </Button>
                )}
                {latest && prompt !== result.template.content && (
                  <Button
                    disabled={busy || disabled}
                    size="small"
                    onClick={() => onPrompt(result.template.content)}
                  >
                    {t("用新版提示词替换草稿")}
                  </Button>
                )}
              </Inline>
              <p>{t("保存后生效，不会更改工具授权。取消编辑可放弃草稿。")}</p>
            </div>
          }
        />
      )}
    </section>
  );
}
