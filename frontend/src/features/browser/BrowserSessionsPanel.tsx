import {useCallback, useEffect, useState} from "react";
import {Button, Card, Empty, List, Modal, Space, Tag, Typography} from "@prism/ui";
import {ArtifactImage} from "@shared/app/ArtifactImage";
import {VisibleWatermark} from "@shared/app/VisibleWatermark";
import {api} from "../../api";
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

/**
 * 浏览器会话面板：只读进程内状态 + 断开按钮。
 *
 * 这些会话是**进程内**的（含 Chrome 子进程与登录态），所以列表每 5 秒自轮询一次；
 * 关掉之后 profile 目录留着，下次调用会重新打开并复用登录态。
 */
export function BrowserSessionsPanel({onError}: {onError: (err: unknown) => void}) {
  const {t} = usePreferences();
  const [items, setItems] = useState<BrowserSession[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [revision, setRevision] = useState(0);
  const [preview, setPreview] = useState<{id: string; path: string} | null>(null);
  const [liveProfile, setLiveProfile] = useState<string | null>(null);

  const load = useCallback(
    (alive: () => boolean) => {
      api
        .browserSessions()
        .then((rows) => {
          if (alive()) setItems(rows);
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

  return (
    <div className="workspace-page browser-sessions-page">
      <Space wrap style={{marginBottom: 12}}>
        <Button onClick={reload} disabled={busy || loading}>
          {t("刷新")}
        </Button>
        <Typography.Text type="secondary">
          {t("每 5 秒自动刷新。会话跑在后端进程里，断开等于关掉那个 Chrome；登录态保留在 profile 目录。")}
        </Typography.Text>
      </Space>

      <List
        loading={loading}
        dataSource={items}
        locale={{
          emptyText: (
            <Empty
              image={Empty.PRESENTED_IMAGE_SIMPLE}
              description={t("当前没有运行中的浏览器会话。Agent 一旦调用 browser.* 就会在这里出现。")}
            />
          ),
        }}
        renderItem={(item) => {
          const screenshot = item.last_screenshot;
          const artifactId = screenshot?.artifact_id;
          return (
            <Card
              size="small"
              style={{marginBottom: 12}}
              title={
                <Space wrap>
                  <b>{item.profile}</b>
                  {item.agent_id ? <Tag color="blue">{item.agent_id}</Tag> : <Tag>{t("共享")}</Tag>}
                </Space>
              }
              extra={
                <Space wrap>
                  <Tag>
                    {t("已运行")} {duration(item.uptime_seconds)}
                  </Tag>
                  <Tag color={item.idle_seconds > 600 ? "orange" : "green"}>
                    {t("空闲")} {duration(item.idle_seconds)}
                  </Tag>
                </Space>
              }
            >
              <Space direction="vertical" size={4} style={{width: "100%"}}>
                <Typography.Text>
                  {t("最近动作")}：{item.last_action ?? t("（还没动作）")}
                </Typography.Text>
                {item.last_url && (
                  <Typography.Text type="secondary" ellipsis style={{maxWidth: "100%"}}>
                    {t("当前页面")}：{item.last_url}
                  </Typography.Text>
                )}
                {item.last_screenshot && (
                  <Typography.Text type="secondary">
                    {t("最近截图")}：{item.last_screenshot.path ?? "-"}
                  </Typography.Text>
                )}
              </Space>
              <Space wrap style={{marginTop: 12}}>
                <Button onClick={() => setLiveProfile(item.profile)}>{t("实时预览")}</Button>
                {artifactId && (
                  <Button
                    onClick={() => setPreview({id: artifactId, path: screenshot?.path ?? "screenshot.png"})}
                  >
                    {t("查看大图")}
                  </Button>
                )}
                <Button danger disabled={busy} onClick={() => void close(item.profile)}>
                  {t("断开")}
                </Button>
              </Space>
            </Card>
          );
        }}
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
