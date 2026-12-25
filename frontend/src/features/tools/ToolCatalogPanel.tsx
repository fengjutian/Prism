import {useEffect, useState} from "react";
import {api, ApiError, type ToolCatalog} from "../../api";
import {usePreferences} from "../../preferences/Preferences";
import {confirmDialog, Alert, Button, Card, FormItem, Input, Select, Inline, Spin} from "@prism/ui";
import type {Agent} from "../../types";

export function ToolCatalogPanel({
  agents,
  canManage,
  canApply,
}: {
  agents: Agent[];
  canManage: boolean;
  canApply: boolean;
}) {
  const {t} = usePreferences();
  const [items, setItems] = useState<ToolCatalog[] | null>(null);
  /** 后端关闭 tool_catalog_enabled 时整组接口返回 404：此时整个面板不渲染，避免永久停在「加载中」。 */
  const [unavailable, setUnavailable] = useState(false);
  const [catalogId, setCatalogId] = useState("");
  const [agentId, setAgentId] = useState("");
  const [name, setName] = useState("");
  const [tools, setTools] = useState("");
  const [busy, setBusy] = useState(false);
  const [acting, setActing] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const selected = items?.find((item) => item.id === catalogId);
  const agent = agents.find((item) => item.id === agentId);

  useEffect(() => {
    let active = true;
    void api.toolCatalogs().then(
      (catalogs) => {
        if (active) setItems(catalogs);
      },
      (reason) => {
        if (!active) return;
        if (reason instanceof ApiError && reason.status === 404) {
          setUnavailable(true);
          return;
        }
        setError(reason instanceof Error ? reason.message : String(reason));
      },
    );
    return () => {
      active = false;
    };
  }, []);

  async function run(key: string, action: () => Promise<void>) {
    setBusy(true);
    setActing(key);
    setError("");
    setNotice("");
    try {
      await action();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy(false);
      setActing("");
    }
  }

  if (unavailable) return null;
  if (!items) {
    return error ? (
      <Alert type="error" message={error} />
    ) : (
      <Card size="small" title={t("工具目录")}>
        <p role="status" className="muted">
          <Spin size="small" /> {t("加载中…")}
        </p>
      </Card>
    );
  }
  return (
    <Card size="small" title={t("工具目录")}>
      <Inline direction="vertical">
        <FormItem label={t("目录")}>
          <Select
            value={catalogId}
            disabled={busy}
            options={items.map(({id, name}) => ({value: id, label: name}))}
            onChange={(value) => setCatalogId(String(value))}
          />
        </FormItem>
        {selected && (
          <p>
            {selected.description}{" "}
            {selected.tool_names.join("、") ||
              t("空目录。应用后将解除 Agent 的工具绑定限制，平台策略仍然生效。")}
          </p>
        )}
        {selected && canApply && (
          <>
            <FormItem label={t("目标 Agent")}>
              <Select
                value={agentId}
                disabled={busy}
                options={agents.map(({id, name}) => ({value: id, label: name}))}
                onChange={(value) => setAgentId(String(value))}
              />
            </FormItem>
            <Button
              disabled={!agent || busy}
              loading={acting === "apply"}
              onClick={async () => {
                if (
                  !agent ||
                  !(await confirmDialog({
                    title: selected.tool_names.length
                      ? t("将用目录 {0} 覆盖 Agent {1} 的工具绑定。继续？", selected.name, agent.name)
                      : t("将解除 Agent {0} 的工具绑定限制。继续？", agent.name),
                  }))
                )
                  return;
                void run("apply", async () => {
                  await api.applyToolCatalog(selected.id, agent.id);
                  setNotice(t("工具目录已应用"));
                });
              }}
            >
              {t("覆盖 Agent 工具绑定")}
            </Button>
          </>
        )}
        {selected && !selected.is_builtin && canManage && (
          <Button
            danger
            disabled={busy}
            loading={acting === "delete"}
            onClick={async () => {
              if (!(await confirmDialog({title: t("删除工具目录 {0}？", selected.name), danger: true})))
                return;
              void run("delete", async () => {
                await api.deleteToolCatalog(selected.id);
                setItems((current) => current?.filter(({id}) => id !== selected.id) ?? []);
                setCatalogId("");
              });
            }}
          >
            {t("删除目录")}
          </Button>
        )}
        {canManage && (
          <form
            onSubmit={(event) => {
              event.preventDefault();
              if (!name.trim() || busy) return;
              void run("create", async () => {
                const created = await api.createToolCatalog({
                  name: name.trim(),
                  tool_names: [
                    ...new Set(
                      tools
                        .split(/\r?\n/)
                        .map((value) => value.trim())
                        .filter(Boolean),
                    ),
                  ],
                });
                setItems((current) => [...(current ?? []), created]);
                setCatalogId(created.id);
                setName("");
                setTools("");
              });
            }}
          >
            <FormItem label={t("新目录名称")}>
              <Input value={name} maxLength={120} onChange={(event) => setName(event.target.value)} />
            </FormItem>
            <FormItem label={t("已注册的工具名称（每行一个）")}>
              <Input.TextArea value={tools} rows={3} onChange={(event) => setTools(event.target.value)} />
            </FormItem>
            <Button htmlType="submit" disabled={!name.trim() || busy} loading={acting === "create"}>
              {t("新建目录")}
            </Button>
          </form>
        )}
        {notice && <p role="status">{notice}</p>}
        {error && <Alert type="error" message={error} />}
      </Inline>
    </Card>
  );
}
