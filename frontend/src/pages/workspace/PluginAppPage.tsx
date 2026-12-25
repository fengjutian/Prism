import {Empty, Spin} from "@prism/ui";
import * as React from "react";
import * as ReactDOM from "react-dom/client";
import {Fragment, jsx, jsxs} from "react/jsx-runtime";
import {useEffect, useState} from "react";
import {useParams} from "react-router-dom";
import {api, request} from "../../api";
import {getApiBase} from "../../client/config";
import {usePreferences} from "../../preferences/Preferences";
import type {PluginApp} from "../../types";
import {loadPluginApp, type PluginAppComponent} from "../../features/chat/messages/pluginUi";
import {PluginUiBoundary} from "../../features/chat/messages/PluginUiBoundary";
import "./plugin-app.css";

export function PluginAppPage() {
  const {plugin = "", app = ""} = useParams();
  const {t, language} = usePreferences();
  const [meta, setMeta] = useState<PluginApp | null>(null);
  const [Component, setComponent] = useState<PluginAppComponent | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    let alive = true;
    setMeta(null);
    setComponent(null);
    setError("");
    void api
      .pluginApps()
      .then((apps) => {
        if (!alive) return;
        const found = apps.find((item) => item.plugin === plugin && item.id === app);
        if (!found) {
          setError(t("插件应用不存在或无权访问"));
          return;
        }
        setMeta(found);
        return loadPluginApp(found.plugin, found.id, found.entry_url, found.version).then((component) => {
          if (alive) setComponent(() => component);
        });
      })
      .catch(() => {
        if (alive) setError(t("无法加载插件应用"));
      });
    return () => {
      alive = false;
    };
  }, [app, plugin, t]);

  if (error) {
    return (
      <div className="plugin-app-page">
        <Empty description={error} />
      </div>
    );
  }
  if (!meta || !Component) {
    return (
      <div className="plugin-app-page">
        <Spin />
      </div>
    );
  }

  return (
    <div className="plugin-app-page">
      <PluginUiBoundary
        key={`${plugin}:${app}`}
        fallback={<Empty description={t("插件应用渲染失败")} />}
      >
        <Component
          plugin={plugin}
          app={app}
          version={meta.version}
          apiBase={getApiBase()}
          React={React}
          ReactDOM={ReactDOM}
          jsx={jsx}
          jsxs={jsxs}
          Fragment={Fragment}
          request={request}
        />
      </PluginUiBoundary>
    </div>
  );
}
