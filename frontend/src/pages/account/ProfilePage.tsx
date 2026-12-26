import {UnstyledButton} from "@prism/ui";
/**
 * 个人资料页：改头像、改显示名与邮箱。
 *
 * 三条约束写在页面上，避免被当成「管理员功能」：
 *   1. 只作用于当前登录人（`/me/profile`），没有 user_id 入参；
 *   2. 角色、登录方式、租户是身份事实，只读；
 *   3. 头像与 Agent 头像同一套校验（PNG/JPEG/WebP、大小与边长上限）。
 */
import {useEffect, useState} from "react";
import {ImageOff, Mail, Trash2, Upload, UserRound} from "lucide-react";
import {api} from "../../api";
import {Alert, App, Button, FilePicker, FormItem, Input, Text} from "@prism/ui";
import {BUILTIN_AVATAR_CATEGORIES, BUILTIN_AVATARS, BuiltinAvatar, builtinAvatarFile} from "@prism/ui";
import {UserAvatar} from "@shared/app/UserAvatar";
import {useAuth} from "../../stores/auth";
import {useProfile} from "../../stores/profile";
import {usePreferences} from "../../preferences/Preferences";
import "../../features/profile/profile.css";

const AUTH_METHOD_LABELS: Record<string, string> = {
  password: "账号密码",
  api_key: "API Key",
  oidc: "OIDC 单点登录",
  none: "本地开发模式",
};

const AUTH_SOURCE_LABELS: Record<string, string> = {
  local: "本地账号",
  api_key: "密钥自动建档",
  oidc: "身份源同步",
};

const ROLE_LABELS: Record<string, string> = {
  admin: "管理员",
  developer: "开发者",
  viewer: "只读",
};

function formatTime(value: string | null): string {
  if (!value) return "—";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "—" : date.toLocaleString();
}

export function ProfilePage() {
  const {t} = usePreferences();
  const {message} = App.useApp();
  const profile = useProfile((state) => state.profile);
  const load = useProfile((state) => state.load);
  const apply = useProfile((state) => state.apply);
  const loadMe = useAuth((state) => state.loadMe);

  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [saving, setSaving] = useState(false);
  const [avatarBusy, setAvatarBusy] = useState(false);
  const [avatarCategory, setAvatarCategory] = useState<(typeof BUILTIN_AVATAR_CATEGORIES)[number]>("机器人");
  const [error, setError] = useState("");

  useEffect(() => {
    void load().catch((reason) => {
      setError(reason instanceof Error ? reason.message : String(reason));
    });
  }, [load]);

  // 资料变了就重置表单：保存/换头像后表单里不该留着旧值。
  useEffect(() => {
    if (!profile) return;
    setName(profile.name);
    setEmail(profile.email);
  }, [profile]);

  const dirty = !!profile && (name.trim() !== profile.name || email.trim() !== profile.email);

  async function save() {
    if (saving || !profile) return;
    setSaving(true);
    setError("");
    try {
      const next = await api.updateProfile({name: name.trim(), email: email.trim()});
      apply(next);
      // 标题栏显示的是 /me 里的名字，改完必须跟着刷新。
      void loadMe();
      message.success(t("资料已保存"));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setSaving(false);
    }
  }

  async function upload(file: File | undefined) {
    if (!file || avatarBusy) return;
    setAvatarBusy(true);
    setError("");
    try {
      apply(await api.uploadUserAvatar(file));
      message.success(t("头像已更新"));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setAvatarBusy(false);
    }
  }

  async function clearAvatar() {
    if (avatarBusy) return;
    setAvatarBusy(true);
    setError("");
    try {
      await api.deleteUserAvatar();
      apply(await api.profile());
      message.success(t("已恢复默认头像"));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setAvatarBusy(false);
    }
  }

  async function applyBuiltin(preset: string) {
    if (avatarBusy) return;
    setAvatarBusy(true);
    setError("");
    try {
      // 内置头像先光栅化成 PNG，再走与上传相同的接口与校验。
      apply(await api.uploadUserAvatar(await builtinAvatarFile(preset)));
      message.success(t("头像已更新"));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setAvatarBusy(false);
    }
  }

  if (!profile) {
    return (
      <div className="workspace-page profile-page">
        <div className="profile-loading">
          {error ? (
            <Alert type="error" showIcon message={t("资料加载失败")} description={error} />
          ) : (
            <span className="muted">{t("加载中…")}</span>
          )}
        </div>
      </div>
    );
  }

  const roleLabel = t(ROLE_LABELS[profile.role] ?? profile.role);
  const methodLabel = t(AUTH_METHOD_LABELS[profile.auth_method] ?? profile.auth_method);
  const sourceLabel = t(AUTH_SOURCE_LABELS[profile.auth_source] ?? profile.auth_source);

  return (
    <div className="workspace-page profile-page">
      <header className="profile-hero">
        <div className="profile-hero-avatar">
          <UserAvatar size={88} title={profile.name} />
          <FilePicker
            accept="image/png,image/jpeg,image/webp"
            aria-label={t("上传头像")}
            disabled={avatarBusy}
            onFiles={(files) => void upload(files[0])}
            trigger={(open) => (
              <UnstyledButton
                type="button"
                className="profile-avatar-edit"
                disabled={avatarBusy}
                aria-label={t("更换头像")}
                onClick={open}
              >
                <Upload size={14} aria-hidden="true" />
              </UnstyledButton>
            )}
          />
        </div>
        <div className="profile-hero-meta">
          <h1>{profile.name}</h1>
          <div className="profile-hero-tags">
            <span className="profile-tag is-role">{roleLabel}</span>
            <span className="profile-tag">{methodLabel}</span>
            {profile.platform_admin && <span className="profile-tag is-role">{t("平台超管")}</span>}
          </div>
          <Text as="p" type="secondary" style={{margin: "6px 0 0"}}>
            {t(
              "这里改的是你自己的资料：显示名与头像对所有页面生效，角色和登录方式由账号体系决定，不能在这里修改。",
            )}
          </Text>
        </div>
        <div className="profile-hero-actions">
          <FilePicker
            accept="image/png,image/jpeg,image/webp"
            aria-label={t("上传头像")}
            disabled={avatarBusy}
            onFiles={(files) => void upload(files[0])}
            trigger={(open) => (
              <Button icon={<Upload size={15} aria-hidden="true" />} disabled={avatarBusy} onClick={open}>
                {t("更换头像")}
              </Button>
            )}
          />
          <Button
            danger
            icon={<Trash2 size={15} aria-hidden="true" />}
            disabled={avatarBusy || !profile.avatar_sha256}
            onClick={() => void clearAvatar()}
          >
            {t("恢复默认头像")}
          </Button>
        </div>
      </header>

      {error && <Alert type="error" showIcon message={t("操作失败")} description={error} />}

      <div className="profile-grid">
        <section className="profile-card">
          <div className="profile-card-head">
            <span className="profile-card-icon">
              <UserRound size={17} aria-hidden="true" />
            </span>
            <div>
              <h2>{t("基本资料")}</h2>
              <p>{t("显示名会出现在标题栏、成员列表与审计记录里。")}</p>
            </div>
          </div>
          <FormItem label={t("显示名称")} extra={<small className="muted">{t("最多 120 个字符。")}</small>}>
            <Input value={name} maxLength={120} onChange={(event) => setName(event.target.value)} />
          </FormItem>
          <FormItem
            label={t("邮箱")}
            extra={<small className="muted">{t("用于接收邀请与通知；留空表示不设置。")}</small>}
          >
            <Input
              value={email}
              type="email"
              maxLength={320}
              prefix={<Mail size={14} aria-hidden="true" />}
              onChange={(event) => setEmail(event.target.value)}
            />
          </FormItem>
          <div className="profile-form-actions">
            <Button
              variant="primary"
              disabled={saving || !dirty}
              loading={saving}
              onClick={() => void save()}
            >
              {saving ? t("保存中…") : t("保存资料")}
            </Button>
            <Button
              disabled={saving || !dirty}
              onClick={() => {
                setName(profile.name);
                setEmail(profile.email);
              }}
            >
              {t("撤销修改")}
            </Button>
            <small className="muted">{t("头像单独保存，不需要点这里。")}</small>
          </div>
        </section>

        <section className="profile-card">
          <div className="profile-card-head">
            <span className="profile-card-icon">
              <ImageOff size={17} aria-hidden="true" />
            </span>
            <div>
              <h2>{t("头像")}</h2>
              <p>{t("支持 PNG / JPEG / WebP，建议不超过 256 KB；没有自定义头像时使用自动生成的头像。")}</p>
            </div>
          </div>
          <div className="profile-avatar-row">
            <UserAvatar size={56} shape="square" />
            <div className="profile-avatar-copy">
              <b>{profile.avatar_sha256 ? t("自定义头像") : t("自动生成")}</b>
              <small className="muted">
                {profile.avatar_sha256
                  ? t("最近更新于 {0}", formatTime(profile.avatar_updated_at))
                  : t("按显示名生成，换名字会换一张脸。")}
              </small>
            </div>
          </div>
          <div className="profile-builtin">
            <div className="profile-builtin-head">
              <b>{t("内置头像")}</b>
              <small className="muted">{t("点击头像立即应用。")}</small>
            </div>
            <div className="profile-builtin-tabs" role="group" aria-label={t("选择内置头像")}>
              {BUILTIN_AVATAR_CATEGORIES.map((category) => (
                <Button
                  key={category}
                  size="small"
                  variant={category === avatarCategory ? "primary" : "default"}
                  aria-pressed={category === avatarCategory}
                  onClick={() => setAvatarCategory(category)}
                >
                  {t(category)}
                </Button>
              ))}
            </div>
            <div key={avatarCategory} className="profile-builtin-options">
              {BUILTIN_AVATARS[avatarCategory].map((preset, index) => (
                <UnstyledButton
                  key={preset}
                  type="button"
                  className="profile-builtin-option"
                  disabled={avatarBusy}
                  aria-label={avatarCategory === "机器人" ? t("内置头像 {0}", index + 1) : preset}
                  onClick={() => void applyBuiltin(preset)}
                >
                  <BuiltinAvatar preset={preset} size={40} shape="square" />
                </UnstyledButton>
              ))}
            </div>
          </div>
          <ul className="profile-facts">
            <li>
              <span>{t("账号 ID")}</span>
              <code>{profile.id}</code>
            </li>
            <li>
              <span>{t("角色")}</span>
              <b>{roleLabel}</b>
            </li>
            <li>
              <span>{t("登录方式")}</span>
              <b>{methodLabel}</b>
            </li>
            <li>
              <span>{t("账号来源")}</span>
              <b>{sourceLabel}</b>
            </li>
            <li>
              <span>{t("租户")}</span>
              <b>{profile.tenant_id}</b>
            </li>
            <li>
              <span>{t("创建时间")}</span>
              <b>{formatTime(profile.created_at)}</b>
            </li>
          </ul>
        </section>
      </div>
    </div>
  );
}
