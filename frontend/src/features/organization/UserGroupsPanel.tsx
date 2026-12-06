import {useCallback, useEffect, useState} from "react";
import {
  Alert,
  Button,
  Empty,
  Field,
  Input,
  Modal,
  Popconfirm,
  Select,
  Space,
  Table,
  Tag,
  Typography,
} from "../../shared/ui/kit";
import type {TableColumnsType} from "../../shared/ui/kit";
import {Users} from "lucide-react";
import {api} from "../../api";
import type {UserGroup, UserGroupDetail, UserRow} from "../../types";
import {usePreferences} from "../../preferences/Preferences";
import "./usergroups.css";

/**
 * 用户组管理。
 *
 * 组只是「一批人」的命名容器：成员进出会立刻影响资源分享的可见性，
 * 但不会改变任何人的角色或权限点。没有 `write:members` 的角色可以看
 * 组与成员（排查「为什么他能看到这个 Agent」时需要），但不能改。
 */
export function UserGroupsPanel({
  canManage,
  onError,
}: {
  canManage: boolean;
  onError: (error: unknown) => void;
}) {
  const {t} = usePreferences();
  const [groups, setGroups] = useState<UserGroup[]>([]);
  const [users, setUsers] = useState<UserRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [name, setName] = useState("");
  const [creating, setCreating] = useState(false);
  const [editing, setEditing] = useState<UserGroupDetail | null>(null);
  const [memberIds, setMemberIds] = useState<string[]>([]);
  const [savingMembers, setSavingMembers] = useState(false);

  const reload = useCallback(async () => {
    setLoading(true);
    try {
      const [nextGroups, nextUsers] = await Promise.all([api.userGroups(), api.users()]);
      setGroups(nextGroups);
      setUsers(nextUsers);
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
    if (!name.trim()) return;
    setCreating(true);
    try {
      await api.createUserGroup({name: name.trim()});
      setName("");
      await reload();
    } catch (error) {
      onError(error);
    } finally {
      setCreating(false);
    }
  }

  async function remove(group: UserGroup) {
    try {
      await api.deleteUserGroup(group.id);
      await reload();
    } catch (error) {
      onError(error);
    }
  }

  async function openMembers(group: UserGroup) {
    try {
      const detail = await api.userGroup(group.id);
      setEditing(detail);
      setMemberIds(detail.members.map((member) => member.user_id));
    } catch (error) {
      onError(error);
    }
  }

  async function saveMembers() {
    if (!editing) return;
    setSavingMembers(true);
    try {
      await api.replaceUserGroupMembers(editing.id, memberIds);
      setEditing(null);
      await reload();
    } catch (error) {
      onError(error);
    } finally {
      setSavingMembers(false);
    }
  }

  const columns: TableColumnsType<UserGroup> = [
    {
      title: t("用户组"),
      key: "name",
      render: (_, group) => (
        <Space direction="vertical" size={0}>
          <Typography.Text strong>{group.name}</Typography.Text>
          {group.description && (
            <Typography.Text type="secondary" style={{fontSize: 12}}>
              {group.description}
            </Typography.Text>
          )}
        </Space>
      ),
    },
    {
      title: t("成员"),
      dataIndex: "member_count",
      key: "member_count",
      width: 90,
      render: (value: number) => <Tag>{value}</Tag>,
    },
    {
      title: "",
      key: "actions",
      width: 150,
      align: "right",
      render: (_, group) => (
        <Space size={4}>
          <Button type="link" size="small" onClick={() => void openMembers(group)}>
            {canManage ? t("管理成员") : t("查看成员")}
          </Button>
          {canManage && (
            <Popconfirm
              title={t("删除这个用户组？")}
              description={t("组内成员的共享授权会同时失效。")}
              onConfirm={() => void remove(group)}
            >
              <Button type="link" size="small" danger>
                {t("删除")}
              </Button>
            </Popconfirm>
          )}
        </Space>
      ),
    },
  ];

  return (
    <div>
      <Typography.Paragraph type="secondary">
        {t("把一批人放进同一个组，再把 Agent 共享给这个组：成员进出组时，授权自动跟着生效或失效。")}
      </Typography.Paragraph>

      {canManage ? (
        <div className="user-groups-create">
          <Field label={t("新建用户组")} htmlFor="user-group-name">
            <Input
              id="user-group-name"
              value={name}
              placeholder={t("例如：客服一组")}
              onChange={(event) => setName(event.target.value)}
            />
          </Field>
          <Button type="primary" loading={creating} disabled={!name.trim()} onClick={() => void create()}>
            {t("创建")}
          </Button>
        </div>
      ) : (
        <Alert type="info" showIcon message={t("当前角色只能查看用户组，管理需要 write:members 权限。")} />
      )}

      <Table<UserGroup>
        rowKey="id"
        size="small"
        columns={columns}
        dataSource={groups}
        loading={loading}
        pagination={false}
        style={{marginTop: 12}}
        locale={{
          emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t("还没有用户组。")} />,
        }}
      />

      <Modal
        open={editing !== null}
        title={editing ? t("组成员 · {0}", editing.name) : t("组成员")}
        onCancel={() => setEditing(null)}
        onOk={() => void saveMembers()}
        confirmLoading={savingMembers}
        okText={t("保存")}
        footer={canManage ? undefined : null}
        width={640}
      >
        <div className="user-groups-members">
          <Typography.Text type="secondary">
            {t("按人（而不是按密钥）加入：同一个人换一把密钥登录仍然在组里。")}
          </Typography.Text>
          <Select
            mode="multiple"
            value={memberIds}
            onChange={(value) => setMemberIds(value as string[])}
            disabled={!canManage}
            placeholder={t("选择成员")}
            options={users.map((user) => ({
              value: user.id,
              label: user.display_name ? `${user.display_name} · ${user.subject}` : user.subject,
            }))}
          />
          {editing && editing.members.length > 0 && (
            <Space size={4} wrap>
              {editing.members.map((member) => (
                <Tag key={member.user_id}>{member.display_name || member.user_id}</Tag>
              ))}
            </Space>
          )}
          {editing && editing.members.length === 0 && (
            <Typography.Text type="secondary">
              <Users size={13} aria-hidden="true" /> {t("这个组还没有成员，共享不会生效。")}
            </Typography.Text>
          )}
        </div>
      </Modal>
    </div>
  );
}
