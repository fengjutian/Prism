import {useCallback, useEffect, useState} from "react";
import {confirmDialog, Alert, App, Button, Card, Empty, Input, Modal, Select, Tag, Text} from "@prism/ui";
import {Plug} from "lucide-react";
import {api} from "../../api";
import type {Connector, ConnectorInstance} from "../../types";
import {usePreferences} from "../../preferences/Preferences";
import "./connectors.css";
import {useAuth} from "../../stores/auth";
import {useWorkspace} from "../../stores/workspace";

/**
 * 连接器：目录卡片 + 已建立连接的管理。
 *
 * 两条约定：
 * 1. **凭证只写不读**：服务端不返回任何密文，这里也就没有「回显」的入口；
 * 2. **共享连接要二次确认**：`scope=tenant` 等于把公司账号交给全租户的
 *    Agent，弹窗里的那行字不是装饰。
 */
export function ConnectorsPanel({onError}: {onError?: (error: unknown) => void} = {}) {
  const {t} = usePreferences();
  const {message} = App.useApp();
  const [catalog, setCatalog] = useState<Connector[]>([]);
  const [instances, setInstances] = useState<ConnectorInstance[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState("");
  const [open, setOpen] = useState(false);
  const [entry, setEntry] = useState<Connector | null>(null);
  const [name, setName] = useState("");
  const [scope, setScope] = useState("personal");
  const [values, setValues] = useState<Record<string, string>>({});
  const [confirmed, setConfirmed] = useState(false);
  const [formError, setFormError] = useState("");
  const me = useAuth((state) => state.me);
  const agents = useWorkspace((state) => state.agents);
  const [access, setAccess] = useState<ConnectorInstance | null>(null);
  const [allowedTools, setAllowedTools] = useState("");
  const [allowedAgents, setAllowedAgents] = useState<string[]>([]);
  const [accessError, setAccessError] = useState("");

  async function saveAccess() {
    if (!access || busy) return;
    const names = [
      ...new Set(
        allowedTools
          .split(/\r?\n/)
          .map((name) => name.trim())
          .filter(Boolean),
      ),
    ];
    const removesRestriction =
      (Boolean(access.allowed_tools?.length) && names.length === 0) ||
      (Boolean(access.allowed_agent_ids?.length) && allowedAgents.length === 0);
    if (removesRestriction && !(await confirmDialog({title: t("清空白名单会解除该项限制。确定保存？")})))
      return;
    setBusy(access.id);
    setAccessError("");
    try {
      const updated = await api.updateConnectorAccess(access.id, {
        allowed_tools: names,
        allowed_agent_ids: allowedAgents,
      });
      setInstances((current) => current.map((instance) => (instance.id === updated.id ? updated : instance)));
      setAccess(null);
      message.success(t("授权已保存"));
    } catch (error) {
      setAccessError(error instanceof Error ? error.message : String(error));
    } finally {
      setBusy("");
    }
  }

  const reload = useCallback(async () => {
    const [nextCatalog, nextInstances] = await Promise.all([
      api.listConnectors(),
      api.listConnectorInstances(),
    ]);
    setCatalog(nextCatalog);
    setInstances(nextInstances);
  }, []);

  const report = useCallback(
    (error: unknown) => {
      if (onError) onError(error);
      else message.error(error instanceof Error ? error.message : String(error));
    },
    [message, onError],
  );

  useEffect(() => {
    let alive = true;
    void reload()
      .catch((error) => {
        if (alive) report(error);
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [reload, report]);

  // 授权回跳：/settings?section=connectors&connector=notion&status=connected
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const status = params.get("status");
    if (!status) return;
    if (status === "connected") message.success(t("连接器已连接"));
    else message.error(t("连接器授权失败"));
  }, [message, t]);

  const instanceOf = (kind: string) => instances.find((item) => item.kind === kind);

  const startConnect = (item: Connector) => {
    setEntry(item);
    setName(item.name);
    setScope("personal");
    setValues({});
    setConfirmed(false);
    setFormError("");
    setOpen(true);
  };

  const beginOAuth = async (kind: string, instanceId: string) => {
    const {url} = await api.startConnectorOAuth(kind, instanceId);
    window.location.assign(url);
  };

  const submit = async () => {
    if (!entry) return;
    if (scope === "tenant" && !confirmed) {
      setFormError(t("共享连接需要勾选确认"));
      return;
    }
    setBusy("create");
    try {
      const instance = await api.createConnectorInstance({
        kind: entry.kind,
        name,
        scope,
        credentials: values,
      });
      if (entry.auth_kind === "oauth2") {
        await beginOAuth(entry.kind, instance.id);
        return;
      }
      setOpen(false);
      await reload();
      message.success(t("连接器已连接"));
    } catch (error) {
      setFormError(error instanceof Error ? error.message : String(error));
    } finally {
      setBusy("");
    }
  };

  const run = async (id: string, action: () => Promise<unknown>, done: string) => {
    setBusy(id);
    try {
      await action();
      await reload();
      message.success(done);
    } catch (error) {
      report(error);
    } finally {
      setBusy("");
    }
  };

  const disconnect = async (instance: ConnectorInstance) => {
    setBusy(instance.id);
    try {
      await api.deleteConnectorInstance(instance.id);
      await reload();
      message.success(t("已断开连接"));
    } catch (error) {
      report(error);
    } finally {
      setBusy("");
    }
  };

  if (loading) return <Text type="secondary">{t("加载中…")}</Text>;
  if (!catalog.length) return <Empty description={t("没有可用的连接器")} />;

  return (
    <div className="connectors-panel">
      <div className="connectors-grid">
        {catalog.map((item) => {
          const instance = instanceOf(item.kind);
          const needsAuth = item.auth_kind === "oauth2";
          return (
            <Card key={item.kind} className="connector-card" size="small">
              <div className="connector-card-head">
                <span className="connector-icon" aria-hidden="true">
                  <Plug size={18} />
                </span>
                <div className="connector-title">
                  <b>{item.name}</b>
                  <small>{instance ? instance.name : item.category}</small>
                </div>
                {instance ? (
                  <Tag color={instance.status === "connected" ? "green" : "orange"}>
                    {instance.status === "connected" ? t("已连接") : t("待授权")}
                  </Tag>
                ) : (
                  <Tag>{needsAuth ? "OAuth" : item.auth_kind}</Tag>
                )}
              </div>
              <p className="connector-desc">{item.description}</p>
              <div className="connector-actions">
                {!instance && (
                  <Button type="primary" size="small" onClick={() => startConnect(item)}>
                    {t("连接")}
                  </Button>
                )}
                {instance && (
                  <>
                    {needsAuth && instance.status !== "connected" && (
                      <Button
                        type="primary"
                        size="small"
                        loading={busy === instance.id}
                        onClick={() =>
                          void run(instance.id, () => beginOAuth(item.kind, instance.id), t("已跳转到授权页"))
                        }
                      >
                        {t("去授权")}
                      </Button>
                    )}
                    <Button
                      size="small"
                      loading={busy === instance.id}
                      onClick={() =>
                        void run(instance.id, () => api.testConnectorInstance(instance.id), t("连接正常"))
                      }
                    >
                      {t("测试")}
                    </Button>
                    <Button
                      size="small"
                      loading={busy === instance.id}
                      onClick={() =>
                        void run(instance.id, () => api.syncConnectorTools(instance.id), t("工具已同步"))
                      }
                    >
                      {t("同步工具")}
                    </Button>
                    {me?.permissions.includes("write:tools") && (
                      <Button
                        size="small"
                        disabled={Boolean(busy)}
                        onClick={() => {
                          setAccess(instance);
                          setAllowedTools((instance.allowed_tools ?? []).join("\n"));
                          setAllowedAgents(instance.allowed_agent_ids ?? []);
                          setAccessError("");
                        }}
                      >
                        {t("工具与 Agent 授权")}
                      </Button>
                    )}
                    <Button danger size="small" onClick={() => void disconnect(instance)}>
                      {t("断开")}
                    </Button>
                  </>
                )}
              </div>
            </Card>
          );
        })}
      </div>

      <Modal
        open={Boolean(access)}
        title={access ? `${access.name} · ${t("工具与 Agent 授权")}` : t("工具与 Agent 授权")}
        onCancel={() => {
          if (!busy) setAccess(null);
        }}
        onOk={() => void saveAccess()}
        confirmLoading={Boolean(busy)}
        okText={t("保存")}
      >
        <div className="connector-form">
          <label>
            <span>{t("远程工具白名单（每行一个工具名，留空允许全部工具）")}</span>
            <Input.TextArea
              rows={5}
              value={allowedTools}
              onChange={(event) => setAllowedTools(event.target.value)}
            />
          </label>
          <div>
            <span>{t("允许调用的 Agent（留空允许全部 Agent）")}</span>
            <Select
              mode="multiple"
              value={allowedAgents}
              onChange={(value) => setAllowedAgents(value as string[])}
              options={[
                ...agents.map(({id, name}) => ({value: id, label: name})),
                ...allowedAgents
                  .filter((id) => !agents.some((agent) => agent.id === id))
                  .map((id) => ({value: id, label: id})),
              ]}
            />
          </div>
          {accessError && <Alert type="error" message={accessError} />}
        </div>
      </Modal>
      <Modal
        open={open}
        title={entry ? `${t("连接")} ${entry.name}` : t("连接")}
        onCancel={() => setOpen(false)}
        onOk={() => void submit()}
        okText={t("连接")}
        confirmLoading={busy === "create"}
        destroyOnHidden
      >
        <div className="connector-form">
          <label>
            <span>{t("显示名")}</span>
            <Input value={name} onChange={(event) => setName(event.target.value)} />
          </label>
          <label>
            <span>{t("作用域")}</span>
            <Select
              value={scope}
              onChange={(value) => setScope(String(value))}
              options={[
                {value: "personal", label: t("仅自己使用")},
                {value: "tenant", label: t("全租户共享")},
              ]}
            />
          </label>
          {scope === "tenant" && (
            <Alert
              type="warning"
              showIcon
              message={t("所有 Agent 都将以这个账号操作第三方系统")}
              description={
                <label className="connector-confirm">
                  <input
                    type="checkbox"
                    checked={confirmed}
                    onChange={(event) => setConfirmed(event.target.checked)}
                  />
                  {t("我确认这是公司账号，并接受全租户共享")}
                </label>
              }
            />
          )}
          {entry?.quick_auth_url && (
            <Text type="secondary">
              <a href={entry.quick_auth_url} target="_blank" rel="noopener noreferrer">
                {t("去厂商页面获取凭证")}
              </a>
            </Text>
          )}
          {entry?.credential_fields.map((field) => (
            <label key={field.key}>
              <span>{field.label}</span>
              <Input
                type={field.field_type === "password" ? "password" : "text"}
                placeholder={field.placeholder}
                value={values[field.key] ?? ""}
                onChange={(event) => setValues((prev) => ({...prev, [field.key]: event.target.value}))}
              />
            </label>
          ))}
          {entry?.auth_kind === "oauth2" && (
            <Text type="secondary">{t("点击「连接」后会跳转到厂商页面完成授权。")}</Text>
          )}
          {formError && <Alert type="error" showIcon message={formError} />}
        </div>
      </Modal>
    </div>
  );
}
