import {Globe, ScanEye, Unplug} from "lucide-react";
import type {ReactNode} from "react";
import {Button, Empty, List, Tag} from "@prism/ui";
import {usePreferences} from "../../preferences/Preferences";
import type {BrowserSession} from "../../types";
import {duration} from "./format";
import type {BrowserManagement, BrowserPreviewTarget} from "./types";

export function BrowserSessionList({
  items,
  loading,
  info,
  notice,
  busy,
  startButton,
  onOpenProfiles,
  onClose,
  onLivePreview,
  onPreview,
}: {
  items: BrowserSession[];
  loading: boolean;
  info: BrowserManagement | null;
  notice: string;
  busy: boolean;
  startButton: ReactNode;
  onOpenProfiles: () => void;
  onClose: (profile: string) => void;
  onLivePreview: (profile: string) => void;
  onPreview: (target: BrowserPreviewTarget) => void;
}) {
  const {t} = usePreferences();
  return (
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
                <Button onClick={onOpenProfiles}>{t("查看浏览器环境")}</Button>
              </div>
            }
          />
        ),
      }}
      renderItem={(item) => {
        const screenshot = item.last_screenshot;
        const artifactId = screenshot?.artifact_id;
        return (
          <li className="browser-row browser-session">
            <div className="browser-session-identity">
              <span className="browser-row-icon browser-session-icon">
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
                onClick={() => onLivePreview(item.profile)}
              >
                {t("实时预览")}
              </Button>
              {artifactId && (
                <Button
                  onClick={() => onPreview({id: artifactId, path: screenshot?.path ?? "screenshot.png"})}
                >
                  {t("查看大图")}
                </Button>
              )}
              <Button
                danger
                type="text"
                icon={<Unplug size={15} />}
                disabled={busy || !info?.writable}
                onClick={() => onClose(item.profile)}
              >
                {t("断开")}
              </Button>
            </div>
          </li>
        );
      }}
    />
  );
}
