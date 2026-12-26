import {Clock3, Globe, History, Monitor, Plus, RefreshCw, ScanEye, Unplug} from "lucide-react";
import {useCallback, useEffect, useState} from "react";
import {Tabs, Input, Select, Button, Card, Empty, List, Modal, Inline, Tag, Text, Spin} from "@prism/ui";
import {ArtifactImage} from "@shared/app/ArtifactImage";
import {VisibleWatermark} from "@shared/app/VisibleWatermark";
import {api, request} from "../../api";
import type {BrowserSession} from "../../types";
import {usePreferences} from "../../preferences/Preferences";
import {LiveBrowserPreview} from "./LiveBrowserPreview";
import "./browser-sessions.css";

/** 秒数 → 人话：90 → 1分30秒。面板上只看量级，不需要精确到毫秒。 */
function duration(seconds: number): string {
  const safe = Math.max(0, Math.floor(seconds));
  if (safe < 60) return `${safe}s`;
  const minutes = Math.floor(safe / 60);
  if (minutes < 60) return `${minutes}m${safe % 60}s`;
  const hours = Math.floor(minutes / 60);
  return `${hours}h${minutes % 60}m`;
}

type Environment = {
  profile: string;
  agent_id: string | null;
  name: string | null;
  saved: boolean;
  cookies: boolean;
};
type Management = {
  enabled: boolean;
  writable: boolean;
  ready: boolean;
  headless: boolean;
  limit: number;
  timeout: number;
  chrome: string;
  hosts: string[];
  environments: Environment[];
  history: {
    profile: string;
    started_at: number;
    ended_at: number;
    actions: {at: number; action: string}[];
    last_screenshot: BrowserSession["last_screenshot"];
  }[];
};

export function BrowserSessionsPanel({onError}: {onError: (err: unknown) => void}) {
  const {t} = usePreferences();
  const [items, setItems] = useState<BrowserSession[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [revision, setRevision] = useState(0);
  const [preview, setPreview] = useState<{id: string; path: string} | null>(null);
  const [liveProfile, setLiveProfile] = useState<string | null>(null);

  const [info, setInfo] = useState<Management | null>(null);
  const [tab, setTab] = useState("active");
  const [launching, setLaunching] = useState(false);
  const [profile, setProfile] = useState("");
  const [url, setUrl] = useState("");
  const [mode, setMode] = useState("headless");
  const [expanded, setExpanded] = useState<number | null>(null);
  const load = useCallback(
    (alive: () => boolean) => {
      Promise.all([api.browserSessions(), request<Management>("/browser/management")])
        .then(([rows, management]) => {
          if (alive()) {
            setItems(rows);
            setInfo(management);
          }
        })
        .catch((err) => {
          if (alive()) onError(err);
        })
        .finally(() => {
          if (alive()) setLoading(false);
        });
    },
    [onError],
  );

  // biome-ignore lint/correctness/useExhaustiveDependencies: revision 是手动刷新信号，效果体内无需读取
  useEffect(() => {
    let current = true;
    load(() => current);
    const timer = window.setInterval(() => load(() => current), 5000);
    return () => {
      current = false;
      window.clearInterval(timer);
    };
  }, [load, revision]);

  function reload() {
    setLoading(true);
    setRevision((value) => value + 1);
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
  const active = (
    <List
      loading={loading}
      dataSource={items}
      locale={{
        emptyText: (
          <Empty
            image={Empty.PRESENTED_IMAGE_SIMPLE}
            description={
              <div className="browser-guide">
                <b>{notice || t("暂无运行中的会话")}</b>
                {!notice && (
                  <>
                    <span>{t("选择一个环境启动浏览器，或等待 Agent 调用浏览器工具。")}</span>
                    {startButton}
                  </>
                )}
                <Button onClick={() => setTab("profiles")}>{t("查看浏览器环境")}</Button>
              </div>
            }
          />
        ),
      }}
      renderItem={(item) => {
        const screenshot = item.last_screenshot;
        const artifactId = screenshot?.artifact_id;
        return (
          <li className="browser-session">
            <div className="browser-session-identity">
              <span className="browser-session-icon">
                <Globe size={20} aria-hidden />
              </span>
              <div className="browser-session-copy">
                <div className="browser-session-name">
                  <strong title={item.profile}>{item.profile}</strong>
                  <Tag>
                    {info?.environments.find((env) => env.profile === item.profile)?.name ||
                      item.agent_id ||
                      t("共享")}
                  </Tag>
                </div>
                {item.last_url && <span title={item.last_url}>{item.last_url}</span>}
                {screenshot?.path && (
                  <span title={screenshot.path}>
                    {t("最近截图")}：{screenshot.path}
                  </span>
                )}
              </div>
            </div>
            <div className="browser-session-action">
              <span>{t("最近动作")}</span>
              <strong>{item.last_action ?? t("（还没动作）")}</strong>
            </div>
            <div className="browser-session-times">
              <span>
                {t("已运行")} {duration(item.uptime_seconds)}
              </span>
              <span className={item.idle_seconds >= 60 ? "is-idle" : undefined}>
                {t("空闲")} {duration(item.idle_seconds)}
              </span>
            </div>
            <div className="browser-session-controls">
              <Button
                icon={<ScanEye size={15} />}
                disabled={!info?.writable}
                onClick={() => setLiveProfile(item.profile)}
              >
                {t("实时预览")}
              </Button>
              {artifactId && (
                <Button
                  onClick={() => setPreview({id: artifactId, path: screenshot?.path ?? "screenshot.png"})}
                >
                  {t("查看大图")}
                </Button>
              )}
              <Button
                danger
                type="text"
                icon={<Unplug size={15} />}
                disabled={busy || !info?.writable}
                onClick={() => void close(item.profile)}
              >
                {t("断开")}
              </Button>
            </div>
          </li>
        );
      }}
    />
  );
  const profiles = (
    <div className="browser-stack">
      <Card size="small" title={t("启动配置")} className="browser-config">
        <div className="browser-config-body">
          {notice && <b>{notice}</b>}
          {info && (
            <Inline wrap>
              <Tag>{info.headless ? t("默认无头模式") : t("默认有界面模式")}</Tag>
              <Tag>{t("进程上限 {0} 个会话", info.limit)}</Tag>
              <Tag>{info.timeout > 0 ? t("空闲 {0} 分钟后回收", info.timeout) : t("不自动回收")}</Tag>
            </Inline>
          )}
          {info?.writable && (
            <>
              <span>{t("Chrome 路径：{0}", info.chrome || t("自动检测"))}</span>
              <span>{t("允许的主机：{0}", info.hosts.join(", ") || t("未设置白名单"))}</span>
              <Text type="secondary">
                {t(
                  "Chrome 路径和白名单由后端 BROWSER_CHROME_BIN、BROWSER_ALLOWED_HOSTS 配置。代理沿用 Chrome 的系统或企业策略。",
                )}
              </Text>
            </>
          )}
          {info?.ready && (
            <Text type="secondary">
              {t("断开后保留本地环境。Cookie 文件不能证明登录仍有效，请在实时预览中确认。")}
            </Text>
          )}
        </div>
      </Card>
      {!!info?.environments.length && (
        <ul className="browser-env-list">
          {info.environments.map((env) => (
            <li key={env.profile} className="browser-env">
              <span className="browser-env-icon">
                <Globe size={18} aria-hidden />
              </span>
              <div className="browser-env-copy">
                <div className="browser-env-title">
                  <strong>{env.name || t("共享")}</strong>
                  <Tag>
                    {running.has(env.profile) ? t("运行中") : env.saved ? t("已保存环境") : t("未创建")}
                  </Tag>
                  {env.cookies && <Tag color="blue">{t("存在 Cookie 文件")}</Tag>}
                </div>
                <span className="browser-env-profile">{env.profile}</span>
              </div>
              <div className="browser-env-action">
                {running.has(env.profile) ? (
                  <Button onClick={() => setLiveProfile(env.profile)}>{t("实时预览")}</Button>
                ) : (
                  <Button disabled={busy} onClick={() => openLaunch(env)}>
                    {env.saved ? t("复用环境") : t("启动浏览器")}
                  </Button>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
  const history = (
    <div className="browser-stack">
      <Text type="secondary">
        {t("仅显示本进程最近保留的最多 50 个已断开会话，每个会话最多展示 30 条动作。服务重启后清空。")}
      </Text>
      {loading && !info && (
        <p role="status" className="muted">
          <Spin size="small" /> {t("正在加载浏览器环境")}
        </p>
      )}
      {!loading && !info?.history.length && <Empty description={t("暂无已断开的会话")} />}
      {!!info?.history.length && (
        <ul className="browser-history-list">
          {info.history.map((row) => {
            const id = row.last_screenshot?.artifact_id;
            const open = expanded === row.started_at;
            return (
              <li key={row.started_at} className="browser-history">
                <span className="browser-history-icon">
                  <History size={18} aria-hidden />
                </span>
                <div className="browser-history-copy">
                  <div className="browser-history-title">
                    <strong>{row.profile}</strong>
                    <Tag>{duration(row.ended_at - row.started_at)}</Tag>
                  </div>
                  <span className="browser-history-meta">
                    {new Date(row.started_at * 1000).toLocaleString()} —{" "}
                    {new Date(row.ended_at * 1000).toLocaleString()}
                  </span>
                </div>
                <div className="browser-history-actions">
                  <Button
                    size="small"
                    disabled={!row.actions.length}
                    onClick={() => setExpanded(open ? null : row.started_at)}
                  >
                    {t("操作记录（{0}）", row.actions.length)}
                  </Button>
                  {id && (
                    <Button
                      size="small"
                      onClick={() => setPreview({id, path: row.last_screenshot?.path ?? "screenshot.png"})}
                    >
                      {t("最近截图")}
                    </Button>
                  )}
                </div>
                {open && (
                  <ol className="browser-history-events">
                    {row.actions.map((event) => (
                      <li key={event.at}>
                        <span>{new Date(event.at * 1000).toLocaleTimeString()}</span>
                        <span>{event.action}</span>
                      </li>
                    ))}
                  </ol>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
  return (
    <div className="workspace-page browser-sessions-page">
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
          <strong>{info ? items.length : "—"}</strong>
        </div>
        <div>
          <Clock3 size={17} aria-hidden />
          {t("空闲至少 1 分钟")}
          <strong>{info ? idle : "—"}</strong>
        </div>
        <div>
          <History size={17} aria-hidden />
          {t("近期已断开")}
          <strong>{info?.history.length ?? "—"}</strong>
        </div>
      </div>
      <Tabs
        activeKey={tab}
        onChange={setTab}
        items={[
          {key: "active", label: t("运行会话"), children: active},
          {key: "profiles", label: t("浏览器环境"), children: profiles},
          {key: "history", label: t("历史记录"), children: history},
        ]}
      />
      <Modal
        open={launching}
        title={t("启动浏览器")}
        onCancel={() => setLaunching(false)}
        footer={
          <Inline>
            <Button disabled={busy} onClick={() => setLaunching(false)}>
              {t("取消")}
            </Button>
            <Button type="primary" loading={busy} disabled={!selected || busy} onClick={() => void launch()}>
              {t("启动并预览")}
            </Button>
          </Inline>
        }
      >
        <div className="browser-stack">
          <b>{t("浏览器环境")}</b>
          <Select
            aria-label={t("浏览器环境")}
            value={profile}
            onChange={setProfile}
            options={choices.map((env) => ({
              value: env.profile,
              label: env.name ? `${env.name} · ${env.profile}` : t("共享"),
            }))}
          />
          {!selected && <Text>{t("该环境不可用，请重新选择。")}</Text>}
          <b>{t("初始网址（可选）")}</b>
          <Input
            aria-label={t("初始网址（可选）")}
            value={url}
            onChange={(event) => setUrl(event.target.value)}
            placeholder="https://example.com"
          />
          <b>{t("启动模式")}</b>
          <Select
            aria-label={t("启动模式")}
            value={mode}
            onChange={setMode}
            options={[
              {value: "headless", label: t("无头模式")},
              {value: "headed", label: t("有界面模式（需要后端桌面）")},
            ]}
          />
          <Text type="secondary">{t("浏览器在后端运行。达到进程上限时会回收最久未使用的会话。")}</Text>
        </div>
      </Modal>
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
