import {useEffect, useState} from "react";
import {api} from "../../api";
import type {ReactNode} from "react";
import {useSearchParams} from "react-router-dom";
import {
  FolderOpen,
  Info,
  Keyboard,
  Mic,
  Monitor,
  PanelLeft,
  Plug,
  RefreshCw,
  Server,
  ShieldCheck,
  Sparkles,
} from "lucide-react";
import {Alert, Button, Switch, Text} from "@prism/ui";
import {AppearancePreferences} from "../../preferences/AppearancePreferences";
import {usePreferences} from "../../preferences/Preferences";
import {useServerStatus} from "../../desktop/useServerStatus";
import {ArtifactDirectorySettings} from "../../features/client/LocalDirectorySettings";
import {ServerSettingsDialog} from "../../features/client/ServerSettingsDialog";
import {ConnectorsPanel} from "../../features/connectors/ConnectorsPanel";
import {VoiceProfilesPanel} from "../../features/voice/VoiceProfilesPanel";
import {loadClientInfo} from "../../desktop/runtime";
import type {NativeClientInfo} from "../../desktop/runtime";
import {navigation} from "../../routes/navigation";
import "../../desktop/settings.css";
import "../../features/connectors/connectors.css";

/**
 * 设置页的分区键。
 *
 * 连接、外观、快捷键、关于之间没有先后关系，堆在一页里只会互相稀释；
 * 改成「左侧目录 + 右侧内容」之后，目录常驻、只有选中的分区会被渲染，
 * URL 里也能直接定位：`/settings?section=appearance`。
 */
const SECTION_KEYS = [
  "connection",
  "appearance",
  "navigation",
  "shortcuts",
  "about",
  "connectors",
  "voice",
  "artifact-directory",
] as const;
type SettingsSection = (typeof SECTION_KEYS)[number];

/** 默认分区：没带参数、或参数是脏值时都落回「连接」。 */
function sectionFrom(value: string | null): SettingsSection {
  return SECTION_KEYS.includes(value as SettingsSection) ? (value as SettingsSection) : "connection";
}

interface SectionItem {
  key: SettingsSection;
  label: ReactNode;
  icon: ReactNode;
}

/** 偏好设置页：语言与主题会同步到服务端，换设备登录也跟着走。 */
export function SettingsPage() {
  const {t, synced, hiddenNavItems, setHiddenNavItems} = usePreferences();
  const server = useServerStatus();
  const [serverOpen, setServerOpen] = useState(false);
  const [checkingUpdate, setCheckingUpdate] = useState(false);
  const [updateResult, setUpdateResult] = useState("");
  const [native, setNative] = useState<NativeClientInfo | null>(null);
  const [params, setParams] = useSearchParams();
  // 旧的 `?tab=` 链接继续可用：文档、书签里已经有人那么写了。
  const section = sectionFrom(params.get("section") ?? params.get("tab"));

  useEffect(() => {
    let alive = true;
    void loadClientInfo()
      .then((info) => {
        if (alive) setNative(info);
      })
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, []);

  const changeSection = (key: SettingsSection) => {
    const next = new URLSearchParams(params);
    next.delete("tab");
    next.set("section", key);
    setParams(next, {replace: true});
  };

  const statusLabel =
    server.status === "online"
      ? t("服务已连接")
      : server.status === "checking"
        ? t("正在连接…")
        : t("无法连接服务端");

  const sections: SectionItem[] = [
    {key: "connection", label: t("连接"), icon: <Server size={17} />},
    {key: "appearance", label: t("外观"), icon: <Monitor size={17} />},
    {key: "navigation", label: t("菜单"), icon: <PanelLeft size={17} />},
    {key: "shortcuts", label: t("快捷键"), icon: <Keyboard size={17} />},
    {key: "about", label: t("关于"), icon: <Info size={17} />},
    {key: "connectors", label: t("连接器"), icon: <Plug size={17} />},
    {key: "voice", label: t("语音"), icon: <Mic size={17} />},
    {key: "artifact-directory", label: t("产物目录"), icon: <FolderOpen size={17} />},
  ];

  const connection = (
    <>
      <div className="settings-section-head">
        <span className="settings-section-icon">
          <Server size={18} />
        </span>
        <div>
          <h2>{t("服务器连接")}</h2>
          <p>{t("客户端通过这个地址访问 Agent Core。")}</p>
        </div>
      </div>
      <div className="settings-server-row">
        <div className="settings-server-address">
          <span className={`status-dot is-${server.status}`} aria-hidden="true" />
          <div>
            <code>{server.address}</code>
            <small>
              {statusLabel}
              {server.version ? ` · v${server.version}` : ""}
            </small>
          </div>
        </div>
        <div className="settings-server-actions">
          <Button icon={<RefreshCw size={15} />} onClick={server.check}>
            {t("重新检测")}
          </Button>
          <Button type="primary" onClick={() => setServerOpen(true)}>
            {t("更改服务器")}
          </Button>
        </div>
      </div>
      <div className="settings-meta-grid">
        <div>
          <span>{t("运行环境")}</span>
          <b>{native ? "Tauri" : "Web"}</b>
        </div>
        <div>
          <span>{t("客户端版本")}</span>
          <b>{native?.version || server.version || "—"}</b>
        </div>
        <div>
          <span>{t("系统")}</span>
          <b>{native ? `${native.platform} · ${native.arch}` : t("浏览器")}</b>
        </div>
        <div>
          <span>{t("界面组件")}</span>
          <b>Base UI · Lucide</b>
        </div>
      </div>
    </>
  );

  const appearance = (
    <>
      <div className="settings-section-head">
        <span className="settings-section-icon">
          <Monitor size={18} />
        </span>
        <div>
          <h2>{t("外观与语言")}</h2>
          <p>{t("偏好会保存到服务端，换设备登录也会跟着走。")}</p>
        </div>
      </div>
      <AppearancePreferences />
      <Alert
        type={synced ? "success" : "info"}
        showIcon
        message={synced ? t("已同步到服务端") : t("当前只保存在这台设备的浏览器里")}
      />
    </>
  );

  const shortcuts = (
    <>
      <div className="settings-section-head">
        <span className="settings-section-icon">
          <Keyboard size={18} />
        </span>
        <div>
          <h2>{t("快捷键")}</h2>
          <p>{t("用键盘在桌面工作区里快速移动。")}</p>
        </div>
      </div>
      <ul className="settings-shortcuts">
        <li>
          <span>{t("搜索或跳转")}</span>
          <kbd>Ctrl / ⌘ K</kbd>
        </li>
        <li>
          <span>{t("关闭弹层")}</span>
          <kbd>Esc</kbd>
        </li>
        <li>
          <span>{t("发送消息")}</span>
          <kbd>Enter</kbd>
        </li>
      </ul>
    </>
  );

  const navigationSettings = (
    <>
      <div className="settings-section-head">
        <span className="settings-section-icon">
          <PanelLeft size={18} />
        </span>
        <div>
          <h2>{t("左侧菜单")}</h2>
          <p>{t("选择要在工作区左侧显示的菜单。设置入口始终保留。")}</p>
        </div>
      </div>
      <div className="settings-navigation-actions">
        <Button onClick={() => setHiddenNavItems([])}>{t("全部显示")}</Button>
        <Button
          onClick={() => setHiddenNavItems(navigation.flatMap((group) => group.items.map((item) => item.id)))}
        >
          {t("全部隐藏")}
        </Button>
      </div>
      <div className="settings-navigation-groups">
        {navigation.map((group) => (
          <section key={group.label} className="settings-navigation-group">
            <h3>{t(group.label)}</h3>
            {group.items.map((item) => {
              const visible = !hiddenNavItems.includes(item.id);
              return (
                <div key={item.id} className="settings-navigation-item">
                  <span className="settings-navigation-label">
                    <i aria-hidden="true">{item.icon}</i>
                    {t(item.label)}
                  </span>
                  <Switch
                    size="small"
                    checked={visible}
                    onChange={(checked) =>
                      setHiddenNavItems(
                        checked
                          ? hiddenNavItems.filter((id) => id !== item.id)
                          : [...hiddenNavItems, item.id],
                      )
                    }
                  />
                </div>
              );
            })}
          </section>
        ))}
      </div>
    </>
  );

  async function checkUpdate() {
    setCheckingUpdate(true);
    setUpdateResult("");
    try {
      const result = await api.checkUpdate();
      setUpdateResult(
        result.update_available && result.latest_version
          ? t("服务端可更新至 {0}（当前 {1}）", result.latest_version, result.current_version)
          : result.message,
      );
    } catch (error) {
      setUpdateResult(error instanceof Error ? error.message : t("无法检查更新"));
    } finally {
      setCheckingUpdate(false);
    }
  }

  const about = (
    <>
      <div className="settings-section-head">
        <span className="settings-section-icon">
          <Info size={18} />
        </span>
        <div>
          <h2>{t("关于")}</h2>
          <p>{t("客户端版本、构建方式与开源依赖。")}</p>
        </div>
      </div>
      <div className="settings-about">
        <div className="settings-about-mark">
          <Sparkles size={22} />
        </div>
        <div>
          <h2>Prism Desktop</h2>
          <Text as="p" type="secondary" style={{margin: "4px 0 0"}}>
            {t("原生桌面客户端：Tauri 2 + React + TypeScript。界面基于开源组件与 Lucide 图标构建。")}
          </Text>
        </div>
        <span className="settings-about-badge">
          <ShieldCheck size={13} />
          {t("本地优先")}
        </span>
      </div>
    </>
  );

  const content: Record<SettingsSection, ReactNode> = {
    connection,
    appearance,
    navigation: navigationSettings,
    shortcuts,
    about: (
      <>
        {about}
        <Button
          loading={checkingUpdate}
          disabled={server.status !== "online"}
          onClick={() => void checkUpdate()}
        >
          {t("检查服务端更新")}
        </Button>
        {updateResult && <p role="status">{updateResult}</p>}
      </>
    ),
    connectors: <ConnectorsPanel />,
    voice: <VoiceProfilesPanel />,
    "artifact-directory": <ArtifactDirectorySettings />,
  };

  return (
    <div className="workspace-page settings-page">
      <div className="settings-layout">
        <nav className="settings-menu" aria-label={t("设置分区")}>
          {sections.map((item) => (
            <Button
              key={item.key}
              type="button"
              icon={item.icon}
              className={`settings-menu-item${item.key === section ? " is-active" : ""}`}
              aria-current={item.key === section ? "page" : undefined}
              onClick={() => changeSection(item.key)}
            >
              {item.label}
            </Button>
          ))}
          <div className="settings-menu-status">
            <span className={`status-dot is-${server.status}`} aria-hidden="true" />
            <span>
              {statusLabel}
              {server.version ? ` · v${server.version}` : ""}
            </span>
          </div>
        </nav>
        <div className="settings-content">{content[section]}</div>
      </div>
      <ServerSettingsDialog open={serverOpen} onOpenChange={setServerOpen} />
    </div>
  );
}
