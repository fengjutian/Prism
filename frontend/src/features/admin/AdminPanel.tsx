import {useCallback, useEffect, useState} from "react";
import {
  Alert,
  Button,
  Card,
  CopyButton,
  Empty,
  FormItem,
  Input,
  Select,
  Inline,
  Statistic,
  Table,
  Tabs,
  Tag,
  Heading,
  Text,
} from "@prism/ui";
import {
  Activity,
  Building2,
  FileKey2,
  FileText,
  LayoutDashboard,
  PackageOpen,
  ScrollText,
  UserCog,
  Users,
  Wrench,
} from "lucide-react";
import type {TableColumnsType} from "@prism/ui";
import {api} from "../../api";
import type {
  AdminApiKeyRow,
  AdminMemberRow,
  AdminOverview,
  AdminTenantRow,
  AdminUserRow,
  ImpersonationGrant,
  Me,
} from "../../types";
import {time} from "../../shared/format";
import {usePreferences} from "../../preferences/Preferences";
import {PlatformGuardrailTemplates} from "./PlatformGuardrailTemplates";

/**
 * 平台超管控制台。
 *
 * 与「组织」页的区别：组织页只看**当前租户**，这里看**所有租户**——
 * 租户、成员、密钥都跨租户读，所以服务端全部走 require_platform_admin。
 * 界面上的显隐只是省事，真正的闸门在服务端。
 */
export function AdminPanel({me, onError}: {me: Me | null; onError: (err: unknown) => void}) {
  const {t, language} = usePreferences();
  const [overview, setOverview] = useState<AdminOverview | null>(null);
  const [tenants, setTenants] = useState<AdminTenantRow[]>([]);
  const [selected, setSelected] = useState("");
  const [activeTab, setActiveTab] = useState("overview");
  const [members, setMembers] = useState<AdminMemberRow[]>([]);
  const [keys, setKeys] = useState<AdminApiKeyRow[]>([]);
  const [users, setUsers] = useState<AdminUserRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [grants, setGrants] = useState<ImpersonationGrant[]>([]);
  const [grantsLoading, setGrantsLoading] = useState(false);
  const [grantBusy, setGrantBusy] = useState("");
  const [impTenant, setImpTenant] = useState("");
  const [impReason, setImpReason] = useState("");
  const [impMode, setImpMode] = useState("read_only");
  const [impTtl, setImpTtl] = useState("30");
  const [impToken, setImpToken] = useState("");

  const isPlatformAdmin = me?.platform_admin ?? false;

  const reloadGrants = useCallback(async () => {
    setGrantsLoading(true);
    try {
      setGrants(await api.impersonationGrants());
    } catch (err) {
      onError(err);
    } finally {
      setGrantsLoading(false);
    }
  }, [onError]);

  useEffect(() => {
    if (activeTab === "impersonation") void reloadGrants();
  }, [activeTab, reloadGrants]);

  async function createGrant() {
    if (!impTenant.trim() || impReason.trim().length < 5) return;
    setGrantBusy("create");
    try {
      const created = await api.createImpersonationGrant({
        tenant_id: impTenant.trim(),
        reason: impReason.trim(),
        mode: impMode,
        ttl_minutes: Number(impTtl) || 30,
      });
      setImpToken(created.token);
      setImpReason("");
      await reloadGrants();
    } catch (err) {
      onError(err);
    } finally {
      setGrantBusy("");
    }
  }

  async function revokeGrant(id: string) {
    setGrantBusy(id);
    try {
      await api.revokeImpersonationGrant(id);
      setImpToken("");
      await reloadGrants();
    } catch (err) {
      onError(err);
    } finally {
      setGrantBusy("");
    }
  }

  const reload = useCallback(async () => {
    try {
      const [summary, tenantList] = await Promise.all([api.adminOverview(), api.adminTenants()]);
      setOverview(summary);
      setTenants(tenantList);
    } catch (err) {
      onError(err);
    } finally {
      setLoading(false);
    }
  }, [onError]);

  const reloadDetail = useCallback(
    async (tenantId: string) => {
      if (!tenantId) {
        setMembers([]);
        setKeys([]);
        setUsers([]);
        return;
      }
      try {
        const [memberList, keyList, userList] = await Promise.all([
          api.adminMembers(tenantId),
          api.adminTenantKeys(tenantId),
          api.adminTenantUsers(tenantId).catch(() => [] as AdminUserRow[]),
        ]);
        setMembers(memberList);
        setKeys(keyList);
        setUsers(userList);
      } catch (err) {
        onError(err);
      }
    },
    [onError],
  );

  useEffect(() => {
    void reload();
  }, [reload]);
  useEffect(() => {
    void reloadDetail(selected);
  }, [selected, reloadDetail]);

  /** 把某把密钥改绑到某个人：偏好跟着人走，不跟着密钥走。 */
  async function rebind(keyId: string, userId: string) {
    if (!selected) return;
    setBusy(true);
    try {
      await api.rebindApiKeyUser(selected, keyId, userId);
      await reloadDetail(selected);
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  async function setStatus(tenant: AdminTenantRow, status: "active" | "disabled") {
    setBusy(true);
    try {
      await api.setTenantStatus(tenant.id, status);
      await reload();
      if (selected === tenant.id) await reloadDetail(tenant.id);
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  const tenantColumns: TableColumnsType<AdminTenantRow> = [
    {
      title: t("名称"),
      dataIndex: "name",
      key: "name",
      render: (name: string, tenant) => (
        <Button
          type="link"
          style={{paddingInline: 0}}
          onClick={() => {
            setSelected(tenant.id);
            setActiveTab("detail");
          }}
        >
          {name}
        </Button>
      ),
    },
    {
      title: t("租户 ID"),
      dataIndex: "id",
      key: "id",
      render: (value: string) => <Text code>{value}</Text>,
    },
    {
      title: t("状态"),
      dataIndex: "status",
      key: "status",
      width: 100,
      render: (value: string) => <Tag color={value === "active" ? "success" : "error"}>{value}</Tag>,
    },
    {title: t("成员"), dataIndex: "member_count", key: "member_count", width: 80},
    {title: t("密钥"), dataIndex: "api_key_count", key: "api_key_count", width: 80},
    {
      title: t("创建时间"),
      dataIndex: "created_at",
      key: "created_at",
      width: 170,
      render: (value: string) => <Text type="secondary">{time(value, language)}</Text>,
    },
    {
      title: "",
      key: "actions",
      width: 110,
      align: "right",
      render: (_, item) => (
        <Button
          size="small"
          type="text"
          disabled={busy}
          onClick={() => void setStatus(item, item.status === "active" ? "disabled" : "active")}
        >
          {item.status === "active" ? t("停用租户") : t("启用租户")}
        </Button>
      ),
    },
  ];

  const memberColumns: TableColumnsType<AdminMemberRow> = [
    {
      title: t("成员"),
      dataIndex: "subject",
      key: "subject",
      render: (value: string) => <Text code>{value}</Text>,
    },
    {
      title: t("角色"),
      dataIndex: "role",
      key: "role",
      width: 120,
      render: (value: string) => <Tag>{value}</Tag>,
    },
    {
      title: t("加入时间"),
      dataIndex: "created_at",
      key: "created_at",
      width: 170,
      render: (value: string) => <Text type="secondary">{time(value, language)}</Text>,
    },
  ];

  const keyColumns: TableColumnsType<AdminApiKeyRow> = [
    {title: t("名称"), dataIndex: "name", key: "name"},
    {
      title: t("密钥前缀"),
      dataIndex: "key_prefix",
      key: "key_prefix",
      width: 140,
      render: (value: string) => <Text code>{value}</Text>,
    },
    {
      title: t("角色"),
      dataIndex: "role",
      key: "role",
      width: 110,
      render: (value: string, item) => (
        <Inline size={4}>
          <Tag>{value}</Tag>
          {item.is_platform_admin && <Tag color="purple">{t("平台超管")}</Tag>}
        </Inline>
      ),
    },
    {
      title: t("状态"),
      dataIndex: "enabled",
      key: "enabled",
      width: 90,
      render: (value: boolean) => (
        <Tag color={value ? "success" : "default"}>{value ? t("启用") : t("停用")}</Tag>
      ),
    },
    {
      title: t("最近使用"),
      dataIndex: "last_used_at",
      key: "last_used_at",
      width: 170,
      render: (value: string | null) => <Text type="secondary">{value ? time(value, language) : "—"}</Text>,
    },
    {
      title: t("绑定到"),
      key: "user",
      width: 220,
      render: (_, item) => (
        <Select
          size="small"
          style={{minWidth: 200}}
          value={item.user_id ?? undefined}
          placeholder={t("未绑定")}
          disabled={busy || users.length === 0}
          onChange={(value) => void rebind(item.id, value)}
          options={users.map((user) => ({value: user.id, label: user.display_name || user.subject}))}
        />
      ),
    },
  ];

  const userColumns: TableColumnsType<AdminUserRow> = [
    {
      title: t("姓名"),
      dataIndex: "display_name",
      key: "display_name",
      render: (value: string, item) => value || item.subject,
    },
    {
      title: t("标识"),
      dataIndex: "subject",
      key: "subject",
      render: (value: string) => <Text code>{value}</Text>,
    },
    {
      title: t("来源"),
      dataIndex: "auth_source",
      key: "auth_source",
      width: 100,
      render: (value: string) => <Tag>{value}</Tag>,
    },
    {
      title: t("密钥"),
      key: "keys",
      width: 90,
      render: (_, item) => <Text type="secondary">{item.api_keys.length}</Text>,
    },
  ];

  if (!isPlatformAdmin) {
    return (
      <div className="workspace-page">
        <Alert type="warning" showIcon message={t("仅平台超管可访问跨租户控制台。")} />
      </div>
    );
  }

  return (
    <div className="workspace-page admin-page" aria-busy={loading || undefined}>
      <Tabs
        className="workspace-tabs"
        lazy
        activeKey={activeTab}
        onChange={setActiveTab}
        tabBarExtraContent={
          activeTab === "detail" && selected ? <Text type="secondary">{selected}</Text> : undefined
        }
        items={[
          {
            key: "overview",
            icon: <LayoutDashboard className="workspace-tab-icon" aria-hidden="true" />,
            label: t("平台概览"),
            children: (
              <Card size="small" className="admin-overview-card">
                {overview ? (
                  <div className="admin-overview-grid">
                    <div className="admin-stat admin-stat-primary">
                      <span className="admin-stat-icon">
                        <Building2 aria-hidden="true" />
                      </span>
                      <Statistic title={t("租户")} value={overview.tenants} />
                    </div>
                    <div className="admin-stat admin-stat-success">
                      <span className="admin-stat-icon">
                        <Activity aria-hidden="true" />
                      </span>
                      <Statistic title={t("启用租户")} value={overview.active_tenants} />
                    </div>
                    <div className="admin-stat admin-stat-warning">
                      <span className="admin-stat-icon">
                        <FileKey2 aria-hidden="true" />
                      </span>
                      <Statistic title={t("密钥")} value={overview.api_keys} />
                    </div>
                    <div className="admin-stat admin-stat-info">
                      <span className="admin-stat-icon">
                        <Users aria-hidden="true" />
                      </span>
                      <Statistic title={t("成员")} value={overview.memberships} />
                    </div>
                    <div className="admin-stat admin-stat-purple">
                      <span className="admin-stat-icon">
                        <Wrench aria-hidden="true" />
                      </span>
                      <Statistic title={t("工具定义")} value={overview.tool_definitions} />
                    </div>
                    <div className="admin-stat admin-stat-sky">
                      <span className="admin-stat-icon">
                        <LayoutDashboard aria-hidden="true" />
                      </span>
                      <Statistic title={t("运行")} value={overview.runs} />
                    </div>
                    <div className="admin-stat admin-stat-rose">
                      <span className="admin-stat-icon">
                        <PackageOpen aria-hidden="true" />
                      </span>
                      <Statistic title={t("产物")} value={overview.artifacts} />
                    </div>
                    <div className="admin-stat admin-stat-danger">
                      <span className="admin-stat-icon">
                        <ScrollText aria-hidden="true" />
                      </span>
                      <Statistic title={t("审计记录")} value={overview.audit_logs} />
                    </div>
                  </div>
                ) : (
                  <Text type="secondary">{t("加载中…")}</Text>
                )}
              </Card>
            ),
          },

          {
            key: "tenants",
            icon: <Building2 className="workspace-tab-icon" aria-hidden="true" />,
            label: t("全部租户"),
            children: (
              <Card size="small">
                <Table<AdminTenantRow>
                  rowKey="id"
                  size="small"
                  columns={tenantColumns}
                  dataSource={tenants}
                  loading={loading}
                  pagination={false}
                  scroll={{x: 640}}
                  rowClassName={(item) => (item.id === selected ? "admin-row-active" : "")}
                  locale={{
                    emptyText: (
                      <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t("还没有任何租户。")} />
                    ),
                  }}
                />
              </Card>
            ),
          },

          {
            key: "impersonation",
            icon: <UserCog className="workspace-tab-icon" aria-hidden="true" />,
            label: t("代操作"),
            children: (
              <Card size="small" className="admin-impersonation-card">
                <div className="admin-impersonation">
                  <Alert
                    type="warning"
                    showIcon
                    message={t("代操作会以目标租户身份执行操作")}
                    description={t(
                      "以目标租户身份排查问题：必须填原因、限时、只读写与否可调；写操作全部留审计。",
                    )}
                  />
                  <div className="admin-impersonation-form">
                    <div className="admin-impersonation-fields">
                      <FormItem label={t("目标租户")} required>
                        <Input
                          value={impTenant}
                          onChange={(event) => setImpTenant(event.target.value)}
                          placeholder={t("租户 ID，例如 acme")}
                        />
                      </FormItem>
                      <FormItem label={t("原因（至少 5 字）")} required>
                        <Input
                          value={impReason}
                          placeholder={t("说明为什么需要该租户的访问权限")}
                          onChange={(event) => setImpReason(event.target.value)}
                        />
                      </FormItem>
                    </div>
                    <div className="admin-impersonation-controls">
                      <FormItem label={t("访问模式")} className="admin-impersonation-mode">
                        <Select
                          size="middle"
                          value={impMode}
                          onChange={(value) => setImpMode(value)}
                          options={[
                            {value: "read_only", label: t("只读")},
                            {value: "read_write", label: t("读写")},
                          ]}
                        />
                      </FormItem>
                      <FormItem label={t("有效期（分钟）")} className="admin-impersonation-ttl">
                        <Input
                          value={impTtl}
                          onChange={(event) => setImpTtl(event.target.value)}
                          inputMode="numeric"
                        />
                      </FormItem>
                      <Button
                        type="primary"
                        size="middle"
                        loading={grantBusy === "create"}
                        disabled={
                          !impTenant.trim() ||
                          impReason.trim().length < 5 ||
                          (grantBusy !== "" && grantBusy !== "create")
                        }
                        onClick={() => void createGrant()}
                      >
                        {t("创建代操作令牌")}
                      </Button>
                    </div>
                    {impToken && (
                      <Alert
                        type="warning"
                        showIcon
                        message={t("令牌只显示一次")}
                        description={
                          <Text code className="admin-impersonation-token-code">
                            {impToken}
                          </Text>
                        }
                        action={<CopyButton value={impToken} label={t("复制令牌")} />}
                      />
                    )}
                  </div>
                  <section className="admin-impersonation-history">
                    <div className="admin-impersonation-history-head">
                      <Heading level={5}>{t("授权记录")}</Heading>
                      {grants.length > 0 && <Tag>{grants.length}</Tag>}
                    </div>
                    <Table<ImpersonationGrant>
                      rowKey="id"
                      size="small"
                      pagination={false}
                      dataSource={grants}
                      loading={grantsLoading}
                      scroll={{x: 620}}
                      locale={{
                        emptyText: (
                          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t("还没有代操作授权。")} />
                        ),
                      }}
                      columns={[
                        {
                          title: t("租户"),
                          dataIndex: "tenant_id",
                          key: "tenant_id",
                          render: (value: string) => <Text code>{value}</Text>,
                        },
                        {title: t("原因"), dataIndex: "reason", key: "reason"},
                        {
                          title: t("模式"),
                          dataIndex: "mode",
                          key: "mode",
                          width: 100,
                          render: (value: string) => (
                            <Tag color={value === "read_write" ? "orange" : "default"}>
                              {value === "read_write" ? t("读写") : t("只读")}
                            </Tag>
                          ),
                        },
                        {
                          title: t("过期"),
                          dataIndex: "expires_at",
                          key: "expires_at",
                          width: 170,
                          render: (value: string) => time(value, language),
                        },
                        {
                          title: "",
                          key: "actions",
                          width: 90,
                          align: "right",
                          render: (_, row) =>
                            row.revoked_at ? (
                              <Tag>{t("已撤销")}</Tag>
                            ) : (
                              <Button
                                size="small"
                                danger
                                loading={grantBusy === row.id}
                                disabled={grantBusy !== "" && grantBusy !== row.id}
                                onClick={() => void revokeGrant(row.id)}
                              >
                                {t("撤销")}
                              </Button>
                            ),
                        },
                      ]}
                    />
                  </section>
                </div>
              </Card>
            ),
          },
          {
            key: "detail",
            icon: <FileText className="workspace-tab-icon" aria-hidden="true" />,
            label: t("租户详情"),
            children: (
              <Card size="small">
                {selected ? (
                  <>
                    <Heading level={5}>{t("成员")}</Heading>
                    <Table<AdminMemberRow>
                      rowKey="id"
                      size="small"
                      columns={memberColumns}
                      dataSource={members}
                      pagination={false}
                      scroll={{x: 480}}
                      locale={{
                        emptyText: (
                          <Empty
                            image={Empty.PRESENTED_IMAGE_SIMPLE}
                            description={t("这个租户还没有成员。")}
                          />
                        ),
                      }}
                    />
                    <Heading level={5} style={{marginTop: 18}}>
                      {t("人")}
                    </Heading>
                    <Table<AdminUserRow>
                      rowKey="id"
                      size="small"
                      columns={userColumns}
                      dataSource={users}
                      pagination={false}
                      scroll={{x: 480}}
                      locale={{
                        emptyText: (
                          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t("这个租户还没有人。")} />
                        ),
                      }}
                    />
                    <Heading level={5} style={{marginTop: 18}}>
                      {t("密钥")}
                    </Heading>
                    <Table<AdminApiKeyRow>
                      rowKey="id"
                      size="small"
                      columns={keyColumns}
                      dataSource={keys}
                      pagination={false}
                      scroll={{x: 780}}
                      locale={{
                        emptyText: (
                          <Empty
                            image={Empty.PRESENTED_IMAGE_SIMPLE}
                            description={t("这个租户还没有密钥。")}
                          />
                        ),
                      }}
                    />
                  </>
                ) : (
                  <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t("先在上面选一个租户")}>
                    <Button type="primary" onClick={() => setActiveTab("tenants")}>
                      {t("全部租户")}
                    </Button>
                  </Empty>
                )}
              </Card>
            ),
          },
          {
            key: "templates",
            icon: <Wrench className="workspace-tab-icon" aria-hidden="true" />,
            label: t("策略模板"),
            children: <PlatformGuardrailTemplates onError={onError} />,
          },
        ]}
      />
    </div>
  );
}
