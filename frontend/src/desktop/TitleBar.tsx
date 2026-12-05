import {Button as ShadButton} from "../shared/ui/shadcn";
import {useEffect, useState} from "react";
import {useNavigate} from "react-router-dom";
import {ChevronDown, Copy, Maximize2, Minus, Search, Server, X} from "lucide-react";
import {Button, Dropdown} from "../shared/ui/kit";
import {UserAvatar} from "../shared/ui/UserAvatar";
import {BrandMark} from "./BrandMark";
import {useDesktopUi} from "./ui";
import {useServerStatus} from "./useServerStatus";
import {
  closeWindow,
  isMacOS,
  isTauri,
  isWindowMaximized,
  minimizeWindow,
  onWindowResized,
  toggleMaximizeWindow,
} from "./runtime";
import {serverHost} from "../client/config";
import {useAuth} from "../stores/auth";
import {ServerSettingsDialog} from "../features/client/ServerSettingsDialog";
import {usePreferences} from "../preferences/Preferences";
import "./desktop.css";

/** Native-feeling app chrome. Falls back to a slim web header in Vite dev. */
export function TitleBar() {
  const {t} = usePreferences();
  const token = useAuth((state) => state.token);
  const me = useAuth((state) => state.me);
  const signOut = useAuth((state) => state.signOut);
  const openCommand = useDesktopUi((state) => state.openCommand);
  const {status} = useServerStatus();
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [maximized, setMaximized] = useState(false);
  const navigate = useNavigate();
  const desktop = isTauri();

  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
        if (!useAuth.getState().token) return;
        event.preventDefault();
        openCommand();
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [openCommand]);

  useEffect(() => {
    if (!desktop) return;
    let cancelled = false;
    let dispose: (() => void) | undefined;
    void (async () => {
      setMaximized(await isWindowMaximized());
      dispose = await onWindowResized(async () => {
        if (!cancelled) setMaximized(await isWindowMaximized());
      });
      if (cancelled) dispose?.();
    })();
    return () => {
      cancelled = true;
      dispose?.();
    };
  }, [desktop]);

  const platformClass = isMacOS() ? "is-macos" : "is-windows";

  return (
    <>
      <header className={`titlebar ${platformClass} ${desktop ? "is-desktop" : "is-web"}`}>
        <div className="titlebar-brand" data-tauri-drag-region>
          <BrandMark size={22} />
          <span className="titlebar-product">Prism</span>
          <span className="titlebar-channel">{desktop ? "DESKTOP" : "WEB"}</span>
        </div>
        <div className="titlebar-drag" data-tauri-drag-region />
        <div className="titlebar-actions">
          {token && (
            <ShadButton
              type="button"
              className="titlebar-command"
              onClick={openCommand}
              aria-label={t("搜索或跳转")}
            >
              <Search size={14} aria-hidden="true" />
              <span>{t("搜索或跳转")}</span>
              <kbd>{isMacOS() ? "⌘" : "Ctrl"} K</kbd>
            </ShadButton>
          )}
          <ShadButton
            type="button"
            className="titlebar-server"
            onClick={() => setSettingsOpen(true)}
            title={t("更改服务器")}
          >
            <span className={`status-dot is-${status}`} aria-hidden="true" />
            <Server size={13} aria-hidden="true" />
            <span>{serverHost()}</span>
          </ShadButton>
          {token && (
            <Dropdown
              menu={{
                items: [
                  {key: "profile", label: t("个人资料")},
                  {key: "server", label: t("服务器连接")},
                  {key: "signout", label: t("退出登录")},
                ],
                onClick: ({key}) => {
                  if (key === "profile") navigate("/profile");
                  if (key === "server") setSettingsOpen(true);
                  if (key === "signout") signOut();
                },
              }}
            >
              <Button type="text" className="titlebar-account" aria-label={t("账号菜单")}>
                <UserAvatar size={20} />
                <span className="titlebar-account-copy">
                  <strong>{me?.name ?? t("当前用户")}</strong>
                  {me?.role && <small>{me.role}</small>}
                </span>
                <ChevronDown size={12} aria-hidden="true" />
              </Button>
            </Dropdown>
          )}
          {desktop && (
            <div className="window-controls">
              <ShadButton
                type="button"
                className="window-control"
                aria-label={t("最小化")}
                onClick={() => void minimizeWindow()}
              >
                <Minus size={15} />
              </ShadButton>
              <ShadButton
                type="button"
                className="window-control"
                aria-label={maximized ? t("还原") : t("最大化")}
                onClick={() => void toggleMaximizeWindow()}
              >
                {maximized ? <Copy size={13} /> : <Maximize2 size={13} />}
              </ShadButton>
              <ShadButton
                type="button"
                className="window-control is-close"
                aria-label={t("关闭")}
                onClick={() => void closeWindow()}
              >
                <X size={16} />
              </ShadButton>
            </div>
          )}
        </div>
      </header>
      <ServerSettingsDialog open={settingsOpen} onOpenChange={setSettingsOpen} />
    </>
  );
}
