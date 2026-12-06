import {useCallback, useEffect, useState} from "react";
import {Alert, Button, Empty, Modal, Select, Space, Table, Tag, Typography} from "../../shared/ui/kit";
import type {TableColumnsType} from "../../shared/ui/kit";
import {api} from "../../api";
import type {Agent, UserGroup} from "../../types";
import {usePreferences} from "../../preferences/Preferences";

type Row = {group_id: string; permission: "read" | "use"};

const PERMISSIONS: {value: "read" | "use"; label: string}[] = [
  {value: "read", label: "可查看"},
  {value: "use", label: "可使用（不能改配置）"},
];

/**
 * 把某个 Agent 共享给用户组。
 *
 * 权限只有两档：`read`（能看到、能在列表里找到）与 `use`（能开新会话、
 * 发消息，但不能改 Agent 配置）。没有 `write` 这一档是刻意的——
 * 「共享给别人用」不该等于「把配置编辑权交出去」。
 */
export function AgentShareModal({
  agent,
  open,
  canManage,
  onClose,
  onError,
  onSaved,
}: {
  agent: Agent | null;
  open: boolean;
  canManage: boolean;
  onClose: () => void;
  onError: (error: unknown) => void;
  onSaved?: () => void;
}) {
  const {t} = usePreferences();
  const [groups, setGroups] = useState<UserGroup[]>([]);
  const [rows, setRows] = useState<Row[]>([]);
  const [owners, setOwners] = useState<Record<string, string>>({});
  const [myPermission, setMyPermission] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);

  const load = useCallback(async () => {
    if (!agent) return;
    setLoading(true);
    try {
      const [access, allGroups] = await Promise.all([api.agentAccess(agent.id), api.userGroups()]);
      setGroups(allGroups);
      setRows(
        access.grants.map((grant) => ({
          group_id: grant.group_id,
          permission: grant.permission === "use" ? "use" : "read",
        })),
      );
      setOwners(Object.fromEntries(access.grants.map((grant) => [grant.group_id, grant.group_name])));
      setMyPermission(access.my_permission);
    } catch (error) {
      onError(error);
    } finally {
      setLoading(false);
    }
  }, [agent, onError]);

  useEffect(() => {
    if (open) void load();
  }, [open, load]);

  async function save() {
    if (!agent) return;
    setSaving(true);
    try {
      await api.replaceAgentAccess(agent.id, rows);
      onSaved?.();
      onClose();
    } catch (error) {
      onError(error);
    } finally {
      setSaving(false);
    }
  }

  function addRow() {
    const used = new Set(rows.map((row) => row.group_id));
    const next = groups.find((group) => !used.has(group.id));
    if (!next) return;
    setRows((current) => [...current, {group_id: next.id, permission: "read"}]);
  }

  const columns: TableColumnsType<Row> = [
    {
      title: t("用户组"),
      key: "group_id",
      render: (_, row) => owners[row.group_id] ?? row.group_id,
    },
    {
      title: t("权限"),
      key: "permission",
      width: 240,
      render: (_, row) => (
        <Select
          value={row.permission}
          disabled={!canManage}
          onChange={(value) =>
            setRows((current) =>
              current.map((item) =>
                item.group_id === row.group_id ? {...item, permission: value as Row["permission"]} : item,
              ),
            )
          }
          options={PERMISSIONS.map((item) => ({value: item.value, label: t(item.label)}))}
        />
      ),
    },
    {
      title: "",
      key: "actions",
      width: 80,
      align: "right",
      render: (_, row) =>
        canManage ? (
          <Button
            type="link"
            danger
            size="small"
            onClick={() => setRows((current) => current.filter((item) => item.group_id !== row.group_id))}
          >
            {t("移除")}
          </Button>
        ) : null,
    },
  ];

  const available = groups.filter((group) => !rows.some((row) => row.group_id === group.id));

  return (
    <Modal
      open={open}
      title={agent ? t("共享 · {0}", agent.name) : t("共享")}
      onCancel={onClose}
      onOk={() => void save()}
      okText={t("保存")}
      confirmLoading={saving}
      footer={canManage ? undefined : null}
      width={640}
    >
      <Space direction="vertical" size={12} style={{width: "100%"}}>
        <Typography.Text type="secondary">
          {t("被共享的组员能看到这个 Agent，并可以按上面的权限使用它；改配置仍然只属于有写权限的人。")}
        </Typography.Text>
        {myPermission && (
          <Alert
            type="info"
            showIcon
            message={t("你对这个 Agent 的共享权限：{0}", myPermission === "use" ? t("可使用") : t("可查看"))}
          />
        )}
        <Table<Row>
          rowKey="group_id"
          size="small"
          columns={columns}
          dataSource={rows}
          loading={loading}
          pagination={false}
          locale={{emptyText: <Empty description={t("还没有共享给任何组。")} />}}
        />
        {canManage && (
          <Space>
            <Button onClick={addRow} disabled={available.length === 0 || loading}>
              {t("添加用户组")}
            </Button>
            {available.length === 0 && groups.length === 0 && (
              <Typography.Text type="secondary">
                {t("先去「组织 → 用户组」建一个组，再把成员加进去。")}
              </Typography.Text>
            )}
            {!loading && rows.length > 0 && <Tag>{t("共 {0} 个组", rows.length)}</Tag>}
          </Space>
        )}
      </Space>
    </Modal>
  );
}
