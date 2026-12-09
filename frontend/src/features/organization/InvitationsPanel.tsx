import type {TagColor} from "@ui/kit";
import {useCallback, useEffect, useState} from "react";
import {Alert, Button, Field, Input, Select, Space, Table, Tag, Typography} from "@ui/kit";
import type {TableColumnsType} from "@ui/kit";
import {Copy, MailPlus} from "lucide-react";
import {api} from "../../api";
import type {Invitation, InvitationCreated} from "../../types";
import {usePreferences} from "../../preferences/Preferences";
import {time} from "../../shared/format";
import "./invitations.css";

const ROLES = ["viewer", "developer", "admin"] as const;
const PROVIDERS = ["oidc", "local", "ldap"] as const;
const STATUS: Record<string, {label: string; color: TagColor}> = {
  pending: {label: "待接受", color: "processing"},
  accepted: {label: "已接受", color: "success"},
  expired: {label: "已过期", color: "error"},
};

/**
 * 成员邀请。
 *
 * 令牌明文**只在创建响应里出现一次**，之后列表只显示状态——
 * 所以创建成功后要把令牌留在页面上，给管理员一次复制机会。
 */
export function InvitationsPanel({onError}: {onError: (error: unknown) => void}) {
  const {t, language} = usePreferences();
  const [items, setItems] = useState<Invitation[]>([]);
  const [loading, setLoading] = useState(true);
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<(typeof ROLES)[number]>("viewer");
  const [provider, setProvider] = useState<(typeof PROVIDERS)[number]>("oidc");
  const [ttl, setTtl] = useState("168");
  const [creating, setCreating] = useState(false);
  const [created, setCreated] = useState<InvitationCreated | null>(null);

  const reload = useCallback(async () => {
    setLoading(true);
    try {
      setItems((await api.invitations()).items);
    } catch (error) {
      onError(error);
    } finally {
      setLoading(false);
    }
  }, [onError]);

  useEffect(() => {
    void reload();
  }, [reload]);

  async function create() {
    if (!email.trim()) return;
    setCreating(true);
    try {
      const next = await api.createInvitation({
        email: email.trim(),
        role,
        provider,
        expires_in_hours: Number(ttl) || 72,
      });
      setCreated(next);
      setEmail("");
      await reload();
    } catch (error) {
      onError(error);
    } finally {
      setCreating(false);
    }
  }

  async function revoke(id: string) {
    try {
      await api.revokeInvitation(id);
      await reload();
    } catch (error) {
      onError(error);
    }
  }

  async function copyToken() {
    if (!created) return;
    try {
      await navigator.clipboard.writeText(created.token);
    } catch {
      /* 剪贴板不可用时用户仍能手动选中 */
    }
  }

  const columns: TableColumnsType<Invitation> = [
    {title: t("邮箱"), dataIndex: "email", key: "email"},
    {title: t("角色"), dataIndex: "role", key: "role", width: 100},
    {title: t("身份来源"), dataIndex: "provider", key: "provider", width: 100},
    {
      title: t("状态"),
      dataIndex: "status",
      key: "status",
      width: 100,
      render: (value: string) => {
        const meta = STATUS[value] ?? {label: value, color: "default"};
        return <Tag color={meta.color}>{t(meta.label)}</Tag>;
      },
    },
    {
      title: t("过期时间"),
      dataIndex: "expires_at",
      key: "expires_at",
      width: 180,
      render: (value: string) => time(value, language),
    },
    {
      title: "",
      key: "actions",
      width: 90,
      align: "right",
      render: (_, item) => (
        <Button
          type="text"
          danger
          size="small"
          disabled={item.status !== "pending"}
          onClick={() => void revoke(item.id)}
        >
          {t("撤销")}
        </Button>
      ),
    },
  ];

  return (
    <div className="invitations-panel">
      <Typography.Paragraph type="secondary">
        {t("邀请一个成员：先生成一次性令牌发给他，对方登录后用令牌接受，角色以邀请为准。")}
      </Typography.Paragraph>

      <div className="invitations-create">
        <Field label={t("邮箱")} htmlFor="invite-email">
          <Input
            id="invite-email"
            value={email}
            placeholder="teammate@example.com"
            onChange={(event) => setEmail(event.target.value)}
          />
        </Field>
        <Field label={t("角色")}>
          <Select
            value={role}
            onChange={(value) => setRole(value as typeof role)}
            options={ROLES.map((item) => ({value: item, label: item}))}
          />
        </Field>
        <Field label={t("身份来源")}>
          <Select
            value={provider}
            onChange={(value) => setProvider(value as typeof provider)}
            options={PROVIDERS.map((item) => ({value: item, label: item}))}
          />
        </Field>
        <Field label={t("有效期（小时）")}>
          <Input value={ttl} inputMode="numeric" onChange={(event) => setTtl(event.target.value)} />
        </Field>
        <Button
          type="primary"
          icon={<MailPlus size={15} />}
          loading={creating}
          disabled={!email.trim()}
          onClick={() => void create()}
        >
          {t("创建邀请")}
        </Button>
      </div>

      {created && (
        <Alert
          type="success"
          showIcon
          message={t("邀请已创建：令牌只显示这一次")}
          description={
            <Space direction="vertical" size={6}>
              <Typography.Text code>{created.token}</Typography.Text>
              <Space size="small">
                <Button size="small" icon={<Copy size={14} />} onClick={() => void copyToken()}>
                  {t("复制令牌")}
                </Button>
                <span className="muted">{t("收件人：{0}", created.email)}</span>
              </Space>
            </Space>
          }
        />
      )}

      <Table<Invitation>
        rowKey="id"
        size="small"
        columns={columns}
        dataSource={items}
        loading={loading}
        pagination={false}
        style={{marginTop: 12}}
        locale={{emptyText: t("还没有邀请。")}}
      />
    </div>
  );
}
