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
  Select,
  Switch,
  Table,
  Tag,
  Typography,
} from "../../shared/ui/kit";
import type {TableColumnsType} from "../../shared/ui/kit";
import {KeyRound, Plus} from "lucide-react";
import {api} from "../../api";
import type {ApiKeyRow} from "../../types";
import {time} from "../../shared/format";
import {usePreferences} from "../../preferences/Preferences";
import {useAuth} from "../../stores/auth";
import {useUi} from "../../stores/ui";

const ROLES = ["admin", "developer", "viewer"] as const;

export function ApiKeysPage() {
  const {t, language} = usePreferences();
  const me = useAuth((state) => state.me);
  const handleError = useUi((state) => state.handle);
  const {message} = App.useApp();
  const [items, setItems] = useState<ApiKeyRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [creating, setCreating] = useState(false);
  const [creatingOpen, setCreatingOpen] = useState(false);
  const [createdKey, setCreatedKey] = useState<string>("");
  const [name, setName] = useState("");
  const [role, setRole] = useState<string>("viewer");
  const [formError, setFormError] = useState("");
  const canManage = me?.permissions.includes("write:keys") ?? false;

  const reload = useCallback(async () => {
    if (!canManage) {
      setLoading(false);
      return;
    }
    try {
      setItems((await api.apiKeys(0, 200)).items);
    } catch (error) {
      handleError(error);
    } finally {
      setLoading(false);
    }
  }, [canManage, handleError]);

  useEffect(() => {
    void reload();
  }, [reload]);

  async function create() {
    if (!name.trim()) {
      setFormError(t("请填写名称"));
      return;
    }
    setFormError("");
    setCreating(true);
    try {
      const created = await api.createApiKey({
        name: name.trim(),
        role: role as "admin" | "developer" | "viewer",
      });
      setCreatedKey(created.api_key);
      setCreatingOpen(false);
      setName("");
      setRole("viewer");
      await reload();
      message.success(t("密钥创建成功。"));
    } catch (error) {
      handleError(error);
    } finally {
      setCreating(false);
    }
  }

  async function toggle(row: ApiKeyRow, enabled: boolean) {
    setBusy(true);
    try {
      const updated = await api.setApiKeyEnabled(row.id, enabled);
      setItems((current) => current.map((item) => (item.id === updated.id ? updated : item)));
      message.success(t(enabled ? "已启用密钥。" : "已停用密钥。"));
    } catch (error) {
      handleError(error);
    } finally {
      setBusy(false);
    }
  }

  const columns: TableColumnsType<ApiKeyRow> = [
    {
      title: t("名称"),
      dataIndex: "name",
      key: "name",
      render: (value: string, row) => (
        <div className="skill-cell">
          <Typography.Text strong>{value}</Typography.Text>
          <Typography.Text type="secondary">
            <Typography.Text code>{row.key_prefix}…</Typography.Text>
          </Typography.Text>
        </div>
      ),
    },
    {
      title: t("角色"),
      dataIndex: "role",
      key: "role",
      width: 120,
      render: (value: string) => (
        <Tag color={value === "admin" ? "gold" : value === "developer" ? "blue" : "default"}>{value}</Tag>
      ),
    },
    {
      title: t("状态"),
      dataIndex: "enabled",
      key: "enabled",
      width: 100,
      render: (enabled: boolean, row) => (
        <Popconfirm
          title={t(enabled ? "停用后该密钥立即失效，确定？" : "启用后该密钥恢复可用，确定？")}
          okText={t("确定")}
          cancelText={t("取消")}
          disabled={!canManage || busy}
          onConfirm={() => void toggle(row, !enabled)}
        >
          <Switch
            size="small"
            checked={enabled}
            loading={busy}
            disabled={!canManage}
            checkedChildren={t("启用")}
            unCheckedChildren={t("停用")}
          />
        </Popconfirm>
      ),
    },
    {
      title: t("创建时间"),
      dataIndex: "created_at",
      key: "created_at",
      width: 180,
      render: (value: string) => <Typography.Text type="secondary">{time(value, language)}</Typography.Text>,
    },
    {
      title: t("最近使用"),
      dataIndex: "last_used_at",
      key: "last_used_at",
      width: 180,
      render: (value: string | null) =>
        value ? (
          <Typography.Text type="secondary">{time(value, language)}</Typography.Text>
        ) : (
          <Typography.Text type="secondary">—</Typography.Text>
        ),
    },
  ];

  return (
    <div className="workspace-page">
      <Card
        size="small"
        title={t("API 密钥")}
        extra={
          <Button type="primary" icon={<Plus />} disabled={!canManage} onClick={() => setCreatingOpen(true)}>
            {t("创建密钥")}
          </Button>
        }
      >
        <Alert
          type="warning"
          showIcon
          style={{marginBottom: 14}}
          message={t("明文密钥只在创建时显示一次，之后只能看到前缀。")}
        />
        {!canManage ? (
          <Alert type="info" showIcon message={t("当前角色无权管理密钥（需要 admin）。")} />
        ) : (
          <Table<ApiKeyRow>
            rowKey="id"
            size="small"
            columns={columns}
            dataSource={items}
            loading={loading}
            pagination={false}
            scroll={{x: 720}}
            locale={{
              emptyText: (
                <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t("还没有创建任何密钥。")} />
              ),
            }}
          />
        )}
      </Card>

      <Modal
        title={t("创建密钥")}
        open={creatingOpen}
        confirmLoading={creating}
        okText={t("创建")}
        cancelText={t("取消")}
        onOk={() => void create()}
        onCancel={() => setCreatingOpen(false)}
      >
        <div className="ui-dialog-form">
          <Field label={t("名称")} error={formError || undefined}>
            <Input
              maxLength={120}
              placeholder="ci-viewer"
              value={name}
              onChange={(event) => setName(event.target.value)}
            />
          </Field>
          <Field label={t("角色")}>
            <Select
              value={role}
              onChange={setRole}
              options={ROLES.map((item) => ({value: item, label: item}))}
            />
          </Field>
        </div>
      </Modal>

      <Modal
        title={t("请立即保存密钥")}
        open={Boolean(createdKey)}
        closable={false}
        maskClosable={false}
        footer={
          <Button type="primary" onClick={() => setCreatedKey("")}>
            {t("我已保存")}
          </Button>
        }
      >
        <Alert
          type="warning"
          showIcon
          style={{marginBottom: 12}}
          message={t("这个明文只显示一次，关掉后无法再次查看。")}
        />
        <div className="created-key">
          <Typography.Text code style={{wordBreak: "break-all"}}>
            {createdKey}
          </Typography.Text>
          <Button
            size="small"
            onClick={() => {
              void navigator.clipboard?.writeText(createdKey);
              message.success(t("已复制"));
            }}
          >
            {t("复制")}
          </Button>
        </div>
      </Modal>
    </div>
  );
}
