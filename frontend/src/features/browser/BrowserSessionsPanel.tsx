import {Clock3, History, Monitor, Plus, RefreshCw} from "lucide-react";
import {useCallback, useRef, useState} from "react";
import {Button, Inline, Modal, Skeleton, Tabs} from "@prism/ui";
import {ArtifactImage} from "@shared/media/ArtifactImage";
import {VisibleWatermark} from "@shared/app/VisibleWatermark";
import {api, request} from "../../api";
import type {BrowserSession} from "../../types";
import {usePreferences} from "../../preferences/Preferences";
import {usePolling} from "@shared/hooks/usePolling";
import {BrowserEnvironmentList} from "./BrowserEnvironmentList";
import {BrowserHistoryList} from "./BrowserHistoryList";
import {BrowserSessionList} from "./BrowserSessionList";
import {LaunchBrowserModal} from "./LaunchBrowserModal";
import {LiveBrowserPreview} from "./LiveBrowserPreview";
import type {BrowserManagement, BrowserPreviewTarget} from "./types";
import "./browser-sessions.css";

export function BrowserSessionsPanel({onError}: {onError: (err: unknown) => void}) {
  const {t} = usePreferences();
  const [items, setItems] = useState<BrowserSession[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [preview, setPreview] = useState<BrowserPreviewTarget | null>(null);
  const [liveProfile, setLiveProfile] = useState<string | null>(null);

  const [info, setInfo] = useState<BrowserManagement | null>(null);
  const [tab, setTab] = useState("active");
  const [launching, setLaunching] = useState(false);
  const [profile, setProfile] = useState("");
  const [url, setUrl] = useState("");
  const [mode, setMode] = useState("headless");
  const [expanded, setExpanded] = useState<number | null>(null);
  const lastManagement = useRef(0);
  const forceManagement = useRef(false);
  const errorReported = useRef(false);
  const load = useCallback(async () => {
    const needsManagement = forceManagement.current || Date.now() - lastManagement.current >= 30_000;
    forceManagement.current = false;
    try {
      const [rows, management] = await Promise.all([
        api.browserSessions(),
        needsManagement ? request<BrowserManagement>("/browser/management") : Promise.resolve(null),
      ]);
      setItems(rows);
      if (management) {
        setInfo(management);
        lastManagement.current = Date.now();
      }
      errorReported.current = false;
    } catch (err) {
      if (!errorReported.current) {
        errorReported.current = true;
        onError(err);
      }
    } finally {
      setLoading(false);
    }
  }, [onError]);
  const refresh = usePolling(load, 5000);

  function reload() {
    setLoading(true);
    forceManagement.current = true;
    void refresh();
  }

  async function close(profile: string) {
    setBusy(true);
    try {
      await api.closeBrowserSession(profile);
      reload();
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  const running = new Set(items.map((item) => item.profile));
  const choices = info?.environments.filter((env) => !running.has(env.profile)) ?? [];
  const selected = choices.find((env) => env.profile === profile);
  const idle = items.filter((item) => item.idle_seconds >= 60).length;
  const notice = !info
    ? loading
      ? t("正在加载浏览器环境")
      : t("无法读取浏览器环境，请刷新重试")
    : !info.enabled
      ? t("浏览器功能未启用。请在后端设置 BROWSER_ENABLED=true 并重启服务。")
      : !info.writable
        ? t("当前账号仅可查看会话，操作需要 write:tools 权限。")
        : !info.ready
          ? t("缺少浏览器组件，请安装后端 requirements/browser.txt 中的依赖。")
          : "";

  function openLaunch(env = choices[0]) {
    if (!env || !info) return;
    setProfile(env.profile);
    setUrl("");
    setMode(info.headless ? "headless" : "headed");
    setLaunching(true);
  }

  async function launch() {
    if (!selected || busy) return;
    setBusy(true);
    try {
      const result = await request<{profile: string}>("/browser/sessions", {
        method: "POST",
        body: JSON.stringify({
          agent_id: selected.agent_id,
          url: url.trim() || null,
          headless: mode === "headless",
        }),
      });
      setLaunching(false);
      setTab("active");
      reload();
      setLiveProfile(result.profile);
    } catch (err) {
      onError(err);
      reload();
    } finally {
      setBusy(false);
    }
  }

  const startButton = (
    <Button
      type="primary"
      icon={<Plus size={16} />}
      disabled={busy || !choices.length}
      onClick={() => openLaunch()}
    >
      {t("启动浏览器")}
    </Button>
  );

  return (
    <div className="workspace-page browser-sessions-page" aria-busy={loading || undefined}>
      <div className="browser-toolbar">
        <div className="browser-status">
          <span className="browser-enabled" data-enabled={!!info?.enabled}>
            {info?.enabled ? t("功能已启用") : info ? t("功能未启用") : t("状态未知")}
          </span>
          <span>{t("每 5 秒自动刷新")}</span>
        </div>
        <Inline>
          <Button icon={<RefreshCw size={15} />} disabled={busy || loading} onClick={reload}>
            {t("刷新")}
          </Button>
          {startButton}
        </Inline>
      </div>
      <div className="browser-metrics">
        <div>
          <Monitor size={17} aria-hidden />
          {t("运行中")}
          {info ? (
            <strong>{items.length}</strong>
          ) : (
            <Skeleton width={28} height={18} style={{marginLeft: "auto"}} />
          )}
        </div>
        <div>
          <Clock3 size={17} aria-hidden />
          {t("空闲至少 1 分钟")}
          {info ? <strong>{idle}</strong> : <Skeleton width={28} height={18} style={{marginLeft: "auto"}} />}
        </div>
        <div>
          <History size={17} aria-hidden />
          {t("近期已断开")}
          {info ? (
            <strong>{info.history.length}</strong>
          ) : (
            <Skeleton width={28} height={18} style={{marginLeft: "auto"}} />
          )}
        </div>
      </div>
      <Tabs
        activeKey={tab}
        onChange={setTab}
        size="small"
        lazy
        items={[
          {
            key: "active",
            label: t("运行会话"),
            children: (
              <BrowserSessionList
                items={items}
                loading={loading}
                info={info}
                notice={notice}
                busy={busy}
                startButton={startButton}
                onOpenProfiles={() => setTab("profiles")}
                onClose={(profile) => void close(profile)}
                onLivePreview={setLiveProfile}
                onPreview={setPreview}
              />
            ),
          },
          {
            key: "profiles",
            label: t("浏览器环境"),
            children: (
              <BrowserEnvironmentList
                info={info}
                notice={notice}
                running={running}
                busy={busy}
                onLivePreview={setLiveProfile}
                onLaunch={openLaunch}
              />
            ),
          },
          {
            key: "history",
            label: t("历史记录"),
            children: (
              <BrowserHistoryList
                info={info}
                loading={loading}
                expanded={expanded}
                onExpandedChange={setExpanded}
                onPreview={setPreview}
              />
            ),
          },
        ]}
      />
      <LaunchBrowserModal
        open={launching}
        busy={busy}
        choices={choices}
        selected={selected}
        profile={profile}
        url={url}
        mode={mode}
        onProfileChange={setProfile}
        onUrlChange={setUrl}
        onModeChange={setMode}
        onCancel={() => setLaunching(false)}
        onLaunch={() => void launch()}
      />
      <Modal
        open={liveProfile !== null}
        onCancel={() => setLiveProfile(null)}
        footer={null}
        width={960}
        title={t("实时预览")}
      >
        {liveProfile && <LiveBrowserPreview key={liveProfile} profile={liveProfile} />}
      </Modal>
      <Modal
        open={preview !== null}
        onCancel={() => setPreview(null)}
        footer={null}
        width={960}
        title={t("最近截图")}
      >
        {preview && (
          <div className="watermark-host">
            <ArtifactImage key={preview.id} artifact={preview} />
            <VisibleWatermark scope={preview.path} />
          </div>
        )}
      </Modal>
    </div>
  );
}
