import {useCallback, useEffect, useRef, useState} from "react";
import {useNavigate} from "react-router-dom";
import {
  Alert,
  Button,
  Descriptions,
  Empty,
  Input,
  Select,
  Space,
  Table,
  Tabs,
  Tag,
  Typography,
} from "@prism/ui";
import {Building2, Users, UsersRound, HardDrive, MailPlus, Package, SlidersHorizontal} from "lucide-react";
import type {TableColumnsType} from "@prism/ui";
import {ApiError, api} from "../../api";
import type {Me, Membership, Tenant} from "../../types";
import {time} from "../../shared/format";
import {BackupPanel} from "../backup/BackupPanel";
import {RuntimeSettingsPanel} from "./RuntimeSettingsPanel";
import {InvitationsPanel} from "./InvitationsPanel";
import {UserGroupsPanel} from "./UserGroupsPanel";
import {ExpertMarketPanel} from "./ExpertMarketPanel";
import {usePreferences} from "../../preferences/Preferences";
import {useServerStatus} from "../../desktop/useServerStatus";
import "./organization.css";

const ROLES = ["viewer", "developer", "admin"] as const;
type Role = (typeof ROLES)[number];

export function OrganizationPanel({
  me,
  onError,
  onRestored,
}: {
  me: Me | null;
  onError: (err: unknown) => void;
  onRestored: () => void;
}) {
  const {t, language} = usePreferences();
  const navigate = useNavigate();
  const [tenant, setTenant] = useState<Tenant | null>(null);
  const [members, setMembers] = useState<Membership[]>([]);
  const [subject, setSubject] = useState("");
  const [role, setRole] = useState<Role>("viewer");
  const [newTenantId, setNewTenantId] = useState("");
  const [newTenantName, setNewTenantName] = useState("");
  const [busy, setBusy] = useState(false);
  /** 首屏取数失败：就地显示并提供重试，而不是只往全局提示条扔一句就没了。 */
  const [loadState, setLoadState] = useState<
    Record<
      "tenant" | "members",
      {
        loading: boolean;
        error?: string;
        network?: boolean;
      }
    >
  >({tenant: {loading: true}, members: {loading: true}});
  const requests = useRef<Partial<Record<"tenant" | "members", AbortController>>>({});
  const [activeTab, setActiveTab] = useState("members");

  const canManage = me?.permissions.includes("write:members") ?? false;

  const load = useCallback(async (section: "tenant" | "members") => {
    requests.current[section]?.abort();
    const controller = new AbortController();
    requests.current[section] = controller;
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(10_000)]);
    setLoadState((state) => ({...state, [section]: {loading: true}}));
    try {
      if (section === "tenant") {
        const current = await api.currentTenant(signal);
        if (!controller.signal.aborted) setTenant(current);
      } else {
        const page = await api.memberships(100, signal);
        if (!controller.signal.aborted) setMembers(page.items);
      }
      if (!controller.signal.aborted) setLoadState((state) => ({...state, [section]: {loading: false}}));
    } catch (err) {
      if (controller.signal.aborted) return;
      setLoadState((state) => ({
        ...state,
        [section]: {
          loading: false,
          error: err instanceof Error ? err.message : String(err),
          network: err instanceof ApiError && err.failure === "unreachable",
        },
      }));
    }
  }, []);

  const reload = useCallback(async () => {
    await Promise.all([load("tenant"), load("members")]);
  }, [load]);
  useEffect(() => {
    const activeRequests = requests.current;
    void reload();
    return () => {
      Object.values(activeRequests).forEach((controller) => {
        controller.abort();
      });
    };
  }, [reload]);

  // 后端可能比窗口晚起来：探测从离线回到在线时补一次取数。
  // 没有这一步，一次「服务端还没响应」就会把页面永久留在空表上，只能切页刷新。
  const serverStatus = useServerStatus().status;
  const previousStatus = useRef(serverStatus);
  useEffect(() => {
    const was = previousStatus.current;
    previousStatus.current = serverStatus;
    if (serverStatus === "online" && was === "offline") void reload();
  }, [serverStatus, reload]);

  async function addMember() {
    if (!subject.trim()) return;
    setBusy(true);
    try {
      await api.addMembership({subject: subject.trim(), role});
      setSubject("");
      await reload();
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  async function changeRole(membership: Membership, next: Role) {
    setBusy(true);
    try {
      await api.updateMembership(membership.id, next);
      await reload();
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  async function remove(membership: Membership) {
    setBusy(true);
    try {
      await api.removeMembership(membership.id);
      await reload();
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  async function createTenant() {
    if (!newTenantId.trim()) return;
    setBusy(true);
    try {
      await api.createTenant({id: newTenantId.trim(), name: newTenantName.trim() || newTenantId.trim()});
      setNewTenantId("");
      setNewTenantName("");
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  const columns: TableColumnsType<Membership> = [
    {
      title: t("成员"),
      dataIndex: "subject",
      key: "subject",
      render: (value: string) => <Typography.Text code>{value}</Typography.Text>,
    },
    {
      title: t("角色"),
      dataIndex: "role",
      key: "role",
      width: 150,
      render: (value: Role, item) =>
        canManage ? (
          <Select
            size="small"
            value={value}
            disabled={busy}
            style={{width: 120}}
            onChange={(next) => void changeRole(item, next as Role)}
            options={ROLES.map((option) => ({value: option, label: option}))}
          />
        ) : (
          <Tag>{value}</Tag>
        ),
    },
    {
      title: t("加入时间"),
      dataIndex: "created_at",
      key: "created_at",
      width: 170,
      render: (value: string) => <Typography.Text type="secondary">{time(value, language)}</Typography.Text>,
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
          disabled={!canManage || busy}
          onClick={() => void remove(item)}
        >
          {t("移除")}
        </Button>
      ),
    },
  ];

  function loadNotice(section: "tenant" | "members") {
    const {loading, error, network} = loadState[section];
    const label = t(section === "tenant" ? "当前租户" : "成员");
    if (loading)
      return (
        <div role="status">
          {label} · {t("加载中…")}
        </div>
      );
    if (!error) return null;
    return (
      <Alert
        type="error"
        showIcon
        message={`${label} · ${t("数据未加载")}`}
        description={error}
        action={
          <Space size="small">
            <Button size="small" onClick={() => void load(section)}>
              {t("重试")}
            </Button>
            {network && (
              <Button size="small" type="text" onClick={() => navigate("/settings")}>
                {t("服务器设置")}
              </Button>
            )}
          </Space>
        }
      />
    );
  }

  return (
    <div className="workspace-page">
      <Tabs
        className="workspace-tabs"
        activeKey={activeTab}
        onChange={setActiveTab}
        tabBarExtraContent={
          activeTab === "tenant" ? (
            <Tag>{me?.role ?? "?"}</Tag>
          ) : activeTab === "members" ? (
            <span className="workspace-tabs-hint">
              {t("OIDC 用户的角色以此处为准，会覆盖 token 里的 claim")}
            </span>
          ) : undefined
        }
        items={[
          {
            key: "tenant",
            icon: <Building2 className="workspace-tab-icon" aria-hidden="true" />,
            label: t("当前租户"),
            children: (
              <div className="workspace-tabs-pane organization-tenant-pane">
                {loadNotice("tenant")}
                {tenant && (
                  <Descriptions
                    size="small"
                    column={3}
                    items={[
                      {key: "name", label: t("名称"), children: tenant.name},
                      {
                        key: "id",
                        label: t("租户 ID"),
                        children: <Typography.Text code>{tenant.id}</Typography.Text>,
                      },
                      {
                        key: "status",
                        label: t("状态"),
                        children: (
                          <Tag color={tenant.status === "active" ? "success" : "error"}>{tenant.status}</Tag>
                        ),
                      },
                    ]}
                  />
                )}

                <section className="organization-tenant-provision" aria-label={t("开通新租户")}>
                  <Typography.Title level={5}>{t("开通新租户")}</Typography.Title>
                  {canManage ? (
                    <div className="organization-tenant-fields">
                      <Input
                        aria-label={t("租户 ID")}
                        value={newTenantId}
                        onChange={(event) => setNewTenantId(event.target.value)}
                        placeholder={t("租户 ID，例如 acme")}
                      />
                      <Input
                        aria-label={t("显示名称（可选）")}
                        value={newTenantName}
                        onChange={(event) => setNewTenantName(event.target.value)}
                        placeholder={t("显示名称（可选）")}
                      />
                      <small className="muted">
                        {t("开通后还需要为该租户签发 API Key（POST /api-keys 带 tenant_id）才能使用。")}
                      </small>
                      <Button
                        type="primary"
                        disabled={busy || !newTenantId.trim()}
                        onClick={() => void createTenant()}
                      >
                        {t("开通租户")}
                      </Button>
                    </div>
                  ) : (
                    <Typography.Text type="secondary">
                      {t("当前角色无权开通租户（需要 admin）。")}
                    </Typography.Text>
                  )}
                </section>
              </div>
            ),
          },

          {
            key: "members",
            icon: <Users className="workspace-tab-icon" aria-hidden="true" />,
            label: t("成员"),
            children: (
              <div className="workspace-tabs-pane">
                {canManage ? (
                  <Space.Compact style={{width: "100%", marginBottom: 14}}>
                    <Input
                      value={subject}
                      onChange={(event) => setSubject(event.target.value)}
                      placeholder={t("成员标识，例如 oidc:user-1")}
                    />
                    <Select
                      value={role}
                      onChange={(next) => setRole(next as Role)}
                      style={{width: 120}}
                      options={ROLES.map((option) => ({value: option, label: option}))}
                    />
                    <Button
                      type="primary"
                      disabled={busy || !subject.trim()}
                      onClick={() => void addMember()}
                    >
                      {t("加入")}
                    </Button>
                  </Space.Compact>
                ) : (
                  <Typography.Text type="secondary">
                    {t("当前角色无权管理成员（需要 admin）。")}
                  </Typography.Text>
                )}

                {loadNotice("members")}
                <Table<Membership>
                  rowKey="id"
                  size="small"
                  columns={columns}
                  dataSource={members}
                  loading={loadState.members.loading}
                  pagination={false}
                  scroll={{x: 520}}
                  locale={{
                    emptyText:
                      loadState.members.loading || loadState.members.error ? null : (
                        <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t("该租户还没有成员。")} />
                      ),
                  }}
                />
              </div>
            ),
          },
          {
            key: "user-groups",
            icon: <UsersRound className="workspace-tab-icon" aria-hidden="true" />,
            label: t("用户组"),
            children: (
              <div className="workspace-tabs-pane">
                <UserGroupsPanel canManage={canManage} onError={onError} />
              </div>
            ),
          },
          ...(me?.permissions.includes("write:members")
            ? [
                {
                  key: "invitations",
                  icon: <MailPlus className="workspace-tab-icon" aria-hidden="true" />,
                  label: t("邀请"),
                  children: (
                    <div className="workspace-tabs-pane">
                      <InvitationsPanel onError={onError} />
                    </div>
                  ),
                },
              ]
            : []),
          ...(tenant && me?.permissions.includes("write:agents")
            ? [
                {
                  key: "backup",
                  icon: <HardDrive className="workspace-tab-icon" aria-hidden="true" />,
                  label: t("备份与恢复"),
                  children: (
                    <div className="workspace-tabs-pane">
                      <BackupPanel
                        key={tenant.id}
                        tenantId={tenant.id}
                        onError={onError}
                        onRestored={onRestored}
                      />
                    </div>
                  ),
                },
              ]
            : []),
          ...(me?.permissions.includes("write:agents")
            ? [
                {
                  key: "experts",
                  icon: <Package className="workspace-tab-icon" aria-hidden="true" />,
                  label: t("专家市场"),
                  children: (
                    <div className="workspace-tabs-pane">
                      <ExpertMarketPanel
                        canPublish={me?.role === "admin"}
                        onError={onError}
                        onInstalled={onRestored}
                      />
                    </div>
                  ),
                },
              ]
            : []),
          {
            key: "runtime",
            icon: <SlidersHorizontal className="workspace-tab-icon" aria-hidden="true" />,
            label: t("运行时配置"),
            children: (
              <div className="workspace-tabs-pane">
                <RuntimeSettingsPanel
                  canManage={me?.permissions.includes("write:policy") ?? false}
                  onError={onError}
                />
              </div>
            ),
          },
        ]}
      />
    </div>
  );
}
