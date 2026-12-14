import {
  Collapsible as ShadCollapsible,
  CollapsibleContent as ShadCollapsibleContent,
  CollapsibleTrigger as ShadCollapsibleTrigger,
} from "@ui/shadcn";
import {Alert, List, Typography} from "@ui/kit";
import {Button as UiButton} from "@ui/controls";
import {useState} from "react";
import {Navigate} from "react-router-dom";
import {api} from "../../api";
import {ModelProviders} from "../../features/organization/ModelProviders";
import {usePreferences} from "../../preferences/Preferences";
import {useAuth} from "../../stores/auth";
import {useUi} from "../../stores/ui";

function ModelDiscoveryPanel({onError}: {onError: (err: unknown) => void}) {
  const {t} = usePreferences();
  const [models, setModels] = useState<string[] | null>(null);
  const [checking, setChecking] = useState(false);

  async function check() {
    setChecking(true);
    setModels(null);
    try {
      setModels((await api.discoverModels()).models);
    } catch (err) {
      onError(err);
    } finally {
      setChecking(false);
    }
  }

  return (
    <div className="ui-dialog-form" aria-busy={checking}>
      <section aria-label={t("默认供应商")}>
        <strong>{t("默认供应商")}</strong>
        <ul className="model-provider-presets">
          {["MiniMax", "DeepSeek"].map((provider) => (
            <li key={provider}>{provider}</li>
          ))}
        </ul>
        <p className="muted">{t("连接测试使用服务端当前配置，实际可用模型以测试结果为准。")}</p>
      </section>
      <UiButton style={{justifySelf: "start"}} onClick={() => void check()} disabled={checking}>
        {checking ? t("检查中…") : t("测试连接并列出模型")}
      </UiButton>
      {models && (
        <Alert
          type="success"
          showIcon
          message={`${t("目录连接成功 ·")} ${models.length} ${t("个模型")}`}
          description={
            models.length > 0 && (
              <ShadCollapsible>
                <ShadCollapsibleTrigger>{t("查看模型 ID")}</ShadCollapsibleTrigger>
                <ShadCollapsibleContent>
                  <List
                    size="small"
                    dataSource={models}
                    renderItem={(model) => (
                      <List.Item>
                        <Typography.Text code>{model}</Typography.Text>
                      </List.Item>
                    )}
                  />
                </ShadCollapsibleContent>
              </ShadCollapsible>
            )
          }
        />
      )}
    </div>
  );
}

export function ModelCatalogPage() {
  const me = useAuth((state) => state.me);
  const onError = useUi((state) => state.handle);
  const {t} = usePreferences();
  if (!me?.permissions.includes("write:keys")) return <Navigate to="/chat" replace />;

  return (
    <div className="workspace-page model-catalog-page">
      {me.platform_admin && me.role === "admin" ? (
        <ModelProviders onError={onError} />
      ) : (
        <>
          <p className="muted">{t("新增和编辑模型供应商需要平台超级管理员权限。")}</p>
          <ModelDiscoveryPanel onError={onError} />
        </>
      )}
    </div>
  );
}
