import {Globe} from "lucide-react";
import {Button, Card, Empty, Inline, Tag, Text} from "@prism/ui";
import {usePreferences} from "../../preferences/Preferences";
import type {BrowserEnvironment, BrowserManagement} from "./types";

export function BrowserEnvironmentList({
  info,
  notice,
  running,
  busy,
  onLivePreview,
  onLaunch,
}: {
  info: BrowserManagement | null;
  notice: string;
  running: Set<string>;
  busy: boolean;
  onLivePreview: (profile: string) => void;
  onLaunch: (env: BrowserEnvironment) => void;
}) {
  const {t} = usePreferences();
  return (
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
            <li key={env.profile} className="browser-row browser-env">
              <span className="browser-row-icon browser-env-icon">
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
                  <Button onClick={() => onLivePreview(env.profile)}>{t("实时预览")}</Button>
                ) : (
                  <Button disabled={busy} onClick={() => onLaunch(env)}>
                    {env.saved ? t("复用环境") : t("启动浏览器")}
                  </Button>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}
      {info?.ready && !info.environments.length && (
        <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t("暂无浏览器环境")} />
      )}
    </div>
  );
}
