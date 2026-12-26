import {Button, Inline, Input, Modal, Select, Text} from "@prism/ui";
import {usePreferences} from "../../preferences/Preferences";
import type {BrowserEnvironment} from "./types";

export function LaunchBrowserModal({
  open,
  busy,
  choices,
  selected,
  profile,
  url,
  mode,
  onProfileChange,
  onUrlChange,
  onModeChange,
  onCancel,
  onLaunch,
}: {
  open: boolean;
  busy: boolean;
  choices: BrowserEnvironment[];
  selected: BrowserEnvironment | undefined;
  profile: string;
  url: string;
  mode: string;
  onProfileChange: (value: string) => void;
  onUrlChange: (value: string) => void;
  onModeChange: (value: string) => void;
  onCancel: () => void;
  onLaunch: () => void;
}) {
  const {t} = usePreferences();
  return (
    <Modal
      open={open}
      title={t("启动浏览器")}
      onCancel={onCancel}
      footer={
        <Inline>
          <Button disabled={busy} onClick={onCancel}>
            {t("取消")}
          </Button>
          <Button type="primary" loading={busy} disabled={!selected || busy} onClick={onLaunch}>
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
          onChange={onProfileChange}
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
          onChange={(event) => onUrlChange(event.target.value)}
          placeholder="https://example.com"
        />
        <b>{t("启动模式")}</b>
        <Select
          aria-label={t("启动模式")}
          value={mode}
          onChange={onModeChange}
          options={[
            {value: "headless", label: t("无头模式")},
            {value: "headed", label: t("有界面模式（需要后端桌面）")},
          ]}
        />
        <Text type="secondary">{t("浏览器在后端运行。达到进程上限时会回收最久未使用的会话。")}</Text>
      </div>
    </Modal>
  );
}
