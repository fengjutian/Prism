import {useCallback, useState} from "react";
import {api} from "../../api";
import type {Plugin, PluginConfigField} from "../../types";

export function usePluginConfig({
  agentId,
  onError,
  setBusy,
}: {
  agentId: string;
  onError: (error: unknown) => void;
  setBusy: (busy: boolean) => void;
}) {
  // 每 Agent 配置：字段来自插件清单，值按 Agent 存。
  const [configOpen, setConfigOpen] = useState(false);
  const [configPlugin, setConfigPlugin] = useState<Plugin | null>(null);
  const [configFields, setConfigFields] = useState<PluginConfigField[]>([]);
  const [configValues, setConfigValues] = useState<Record<string, unknown>>({});
  const [configLoading, setConfigLoading] = useState(false);

  const loadPluginConfig = useCallback(
    async (plugin: Plugin, forAgent: string) => {
      if (!forAgent) return;
      setConfigLoading(true);
      try {
        const result = await api.pluginConfig(plugin.name, forAgent);
        setConfigFields(result.fields);
        setConfigValues(result.config);
      } catch (err) {
        onError(err);
      } finally {
        setConfigLoading(false);
      }
    },
    [onError],
  );

  function openPluginConfig(plugin: Plugin) {
    setConfigPlugin(plugin);
    setConfigFields(plugin.config_fields ?? []);
    setConfigValues({});
    setConfigOpen(true);
    void loadPluginConfig(plugin, agentId);
  }

  async function savePluginConfigForm() {
    if (!configPlugin || !agentId) return;
    setBusy(true);
    try {
      const result = await api.savePluginConfig(configPlugin.name, agentId, configValues);
      setConfigValues(result.config);
      setConfigOpen(false);
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  async function resetPluginConfigForm() {
    if (!configPlugin || !agentId) return;
    setBusy(true);
    try {
      await api.resetPluginConfig(configPlugin.name, agentId);
      await loadPluginConfig(configPlugin, agentId);
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  return {
    configOpen,
    setConfigOpen,
    configPlugin,
    configFields,
    configValues,
    setConfigValues,
    configLoading,
    loadPluginConfig,
    openPluginConfig,
    savePluginConfigForm,
    resetPluginConfigForm,
  };
}
