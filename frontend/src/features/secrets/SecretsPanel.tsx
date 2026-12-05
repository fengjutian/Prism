import {useCallback, useEffect, useState} from "react";
import {
  Alert,
  App,
  Button,
  Card,
  Empty,
  Field,
  Input,
  Modal,
  Popconfirm,
  Space,
  Table,
  Tag,
  Typography,
} from "../../shared/ui/kit";
import type {TableColumnsType} from "../../shared/ui/kit";
import {api} from "../../api";
import type {Secret} from "../../types";
import {usePreferences} from "../../preferences/Preferences";

/**
 * 凭据管理。
 *
 * 这里只有**元数据**：没有「查看明文」按钮，因为后端根本不提供——
 * 写进去的凭据只能在工具调用时由服务端解出来。
 */
export function SecretsPanel({canManage, onError}: {canManage: boolean; onError: (error: unknown) => void}) {
  const {t} = usePreferences();
  const {message} = App.useApp();
  const [items, setItems] = useState<Secret[]>([]);
  const [loading, setLoading] = useState(true);
  const [open, setOpen] = useState(false);
  const [saving, setSaving] = useState(false);
  const [name, setName] = useState("");
  const [value, setValue] = useState("");
  const [formError, setFormError] = useState("");

  const reload = useCallback(async () => {
    setLoading(true);
    try {
      setItems(await api.secrets());
    } catch (error) {
      onError(error);
    } finally {
      setLoading(false);
    }
  }, [onError]);

  useEffect(() => {
    void reload();
  }, [reload]);

  async function save() {
    if (!name.trim()) {
      setFormError(t("请填写名称"));
      return;
    }
    if (!/^[A-Za-z][A-Za-z0-9_.-]*$/.test(name.trim())) {
      setFormError(t("只能包含字母、数字、下划线、点与短横线，且以字母开头"));
      return;
    }
    if (!value) {
      setFormError(t("请填写值"));
      return;
    }
    setFormError("");
    setSaving(true);
    try {
      await api.createSecret({name: name.trim(), value});
      message.success(t("已保存。同名再写一次就是轮换。"));
      setName("");
      setValue("");
      setOpen(false);
      await reload();
    } catch (error) {
      onError(error);
    } finally {
      setSaving(false);
    }
  }

  async function remove(record: Secret) {
    try {
      await api.deleteSecret(record.id);
      message.success(t("已删除 {0}。", record.name));
      await reload();
    } catch (error) {
      onError(error);
    }
  }

  const columns: TableColumnsType<Secret> = [
    {
      title: t("名称"),
      dataIndex: "name",
      key: "name",
      render: (value: string) => (
        <Space>
          <Tag color="blue">{value}</Tag>
        </Space>
      ),
    },
    {
      title: t("版本"),
      dataIndex: "key_version",
      key: "key_version",
      width: 90,
      render: (value: number) => <Typography.Text type="secondary">v{value}</Typography.Text>,
    },
    {
      title: t("更新时间"),
      dataIndex: "updated_at",
      key: "updated_at",
      width: 180,
      render: (value: string) => (
        <Typography.Text type="secondary">{new Date(value).toLocaleString()}</Typography.Text>
      ),
    },
    {
      title: t("创建者"),
      dataIndex: "created_by",
      key: "created_by",
      width: 160,
      render: (value: string | null) => <Typography.Text type="secondary">{value ?? "—"}</Typography.Text>,
    },
    {
      title: t("操作"),
      key: "actions",
      width: 120,
      render: (_value: unknown, record: Secret) =>
        canManage ? (
          <Popconfirm
            title={t("删除这个 secret？")}
            description={t("引用它的 Agent 在工具调用时会返回 secret_forbidden。")}
            okText={t("删除")}
            cancelText={t("取消")}
            onConfirm={() => void remove(record)}
          >
            <Button size="small" danger>
              {t("删除")}
            </Button>
          </Popconfirm>
        ) : (
          <Typography.Text type="secondary">{t("只读")}</Typography.Text>
        ),
    },
  ];

  return (
    <div className="workspace-page">
      <Card
        size="small"
        title={t("凭据（Secret）")}
        extra={
          canManage ? (
            <Button type="primary" onClick={() => setOpen(true)}>
              {t("新建 / 轮换")}
            </Button>
          ) : (
            <Tag>{t("只读")}</Tag>
          )
        }
      >
        <Space direction="vertical" size="middle" align="stretch">
          <Alert
            type="info"
            showIcon
            message={t("凭据只写不读")}
            description={t(
              "接口只返回名称与版本；明文仅在工具调用前由服务端解出，不会落库、不会进审计。写入需要服务端配置 SECRETS_KEY，否则返回 503。",
            )}
          />

          <Table<Secret>
            rowKey="id"
            size="small"
            loading={loading}
            columns={columns}
            dataSource={items}
            pagination={false}
            scroll={{x: 620}}
            locale={{
              emptyText: (
                <Empty
                  image={Empty.PRESENTED_IMAGE_SIMPLE}
                  description={t("还没有凭据。工具需要 token 时在这里创建，再到 Agent 上绑定。")}
                />
              ),
            }}
          />

          <Typography.Text type="secondary">
            {t(
              "用法：在 Agent 上绑定名称，然后在工具参数里写 {{secret:名称}}。未绑定的名称会被拒绝（secret_forbidden）。",
            )}
          </Typography.Text>
        </Space>
      </Card>

      <Modal
        title={t("新建 / 轮换凭据")}
        open={open}
        onCancel={() => setOpen(false)}
        onOk={() => void save()}
        confirmLoading={saving}
        okText={t("保存")}
        cancelText={t("取消")}
      >
        <div className="ui-dialog-form">
          <Field label={t("名称")} error={formError || undefined}>
            <Input
              maxLength={120}
              placeholder="GITHUB_TOKEN"
              autoComplete="off"
              value={name}
              onChange={(event) => setName(event.target.value)}
            />
          </Field>
          <Field label={t("值")} extra={t("保存后不可回读；轮换时直接用同名覆盖。")}>
            <Input.Password
              autoComplete="new-password"
              placeholder="ghp_…"
              value={value}
              onChange={(event) => setValue(event.target.value)}
            />
          </Field>
        </div>
      </Modal>
    </div>
  );
}
