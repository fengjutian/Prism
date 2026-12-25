import {useState} from "react";
import {api} from "../../api";
import type {MarketPlugin, Plugin} from "../../types";

export function useToolMarketActions({
  setBusy,
  onError,
  reloadMarket,
  reloadMcp,
  reloadPlugins,
  reloadTools,
  reloadAgentTools,
  showCatalog,
}: {
  setBusy: (value: boolean) => void;
  onError: (error: unknown) => void;
  reloadMarket: () => Promise<void>;
  reloadMcp: () => Promise<void>;
  reloadPlugins: () => Promise<void>;
  reloadTools: () => Promise<void>;
  reloadAgentTools: () => Promise<void>;
  showCatalog: () => void;
}) {
  async function mutate(action: () => Promise<unknown>, refresh: () => Promise<unknown>) {
    setBusy(true);
    try {
      await action();
      await refresh();
    } catch (error) {
      onError(error);
    } finally {
      setBusy(false);
    }
  }

  const refreshCatalog = () => Promise.all([reloadMarket(), reloadPlugins(), reloadTools()]);
  const uploadMarketPackage = (file: File) => mutate(() => api.uploadMarketPackage(file), reloadMarket);
  const installMarket = (item: MarketPlugin) =>
    mutate(
      () => api.installMarketPlugin(item.id),
      async () => {
        await refreshCatalog();
        showCatalog();
      },
    );
  const uninstallMarket = (item: MarketPlugin) =>
    mutate(() => api.uninstallMarketPlugin(item.id), refreshCatalog);
  const upgradePlugin = (item: MarketPlugin) =>
    mutate(() => api.upgradeMarketPlugin(item.id), refreshCatalog);
  const uploadMcpPackage = (file: File) => mutate(() => api.uploadMcpPackage(file), reloadMcp);
  const installMcp = (name: string) => mutate(() => api.installMcpServer(name), reloadMcp);
  const uninstallMcp = (name: string) => mutate(() => api.uninstallMcpServer(name), reloadMcp);
  const installPlugin = (plugin: Plugin) =>
    mutate(
      () => api.registerPlugin(plugin.package || plugin.name, plugin.component),
      async () => {
        await Promise.all([reloadPlugins(), reloadTools()]);
        await reloadAgentTools();
      },
    );

  const [importedSkills, setImportedSkills] = useState<Record<string, string[]>>({});
  async function importSkills(plugin: Plugin) {
    setBusy(true);
    try {
      const result = await api.importPluginSkills(plugin.name);
      setImportedSkills((prev) => ({...prev, [plugin.name]: result.imported}));
    } catch (error) {
      onError(error);
    } finally {
      setBusy(false);
    }
  }

  const toggleHook = (plugin: Plugin, enabled: boolean) =>
    mutate(
      () => (enabled ? api.bindPluginHook(plugin.name) : api.unbindPluginHook(plugin.name)),
      reloadPlugins,
    );

  return {
    uploadMarketPackage,
    installMarket,
    uninstallMarket,
    uploadMcpPackage,
    installMcp,
    uninstallMcp,
    installPlugin,
    importedSkills,
    importSkills,
    toggleHook,
    upgradePlugin,
  };
}
