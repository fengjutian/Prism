import {useCallback, useEffect, useState} from "react";
import {
  Alert,
  App,
  Button,
  Card,
  Field,
  Input,
  Modal,
  Space,
  Switch,
  Table,
  Tag,
  Typography,
} from "../../shared/ui/kit";
import type {TableColumnsType} from "../../shared/ui/kit";
import {api} from "../../api";
import type {RetentionPolicy} from "../../types";
import {usePreferences} from "../../preferences/Preferences";

/**
 * 数据留存策略（FR-7）。
 *
 * 只配「保留多少天」，不提供「立即清理」按钮：一次性删除不可逆，
 * 做成按钮只会让它在某次误点里发生。真正的清理由后台循环按策略执行。
 */
export function RetentionCard({canManage, onError}: {canManage: boolean; onError: (error: unknown) => void}) {
  const {t} = usePreferences();
  const {message} = App.useApp();
  const [policies, setPolicies] = useState<RetentionPolicy[]>([]);
  const [loading, setLoading] = useState(true);
  const [editing, setEditing] = useState<RetentionPolicy | null>(null);
  const [daysText, setDaysText] = useState("0");
  const [enabled, setEnabled] = useState(false);
  const [saving, setSaving] = useState(false);
  const [formError, setFormError] = useState("");

  const reload = useCallback(async () => {
    setLoading(true);
    try {
      setPolicies((await api.retentionPolicies()).items);
    } catch (error) {
      onError(error);
    } finally {
      setLoading(false);
    }
  }, [onError]);

  useEffect(() => {
    void reload();
  }, [reload]);

  function startEdit(policy: RetentionPolicy) {
    setEditing(policy);
    setDaysText(String(policy.days));
    setEnabled(policy.enabled);
    setFormError("");
  }

  async function save() {
    if (!editing) return;
    const days = Number(daysText);
    if (!Number.isFinite(days) || days < 0 || days > 3650) {
      setFormError(t("留存天数必须是 0–3650 之间的整数。"));
      return;
    }
    setSaving(true);
    try {
      await api.updateRetentionPolicy(editing.data_class, {days: Math.floor(days), enabled});
      message.success(t("留存策略已更新。"));
      setEditing(null);
      await reload();
    } catch (error) {
      onError(error);
    } finally {
      setSaving(false);
    }
  }

  const columns: TableColumnsType<RetentionPolicy> = [
    {
      title: t("类别"),
      dataIndex: "label",
      key: "label",
      render: (value: string, record) => (
        <Space>
          <Typography.Text strong>{value}</Typography.Text>
          <Typography.Text code>{record.data_class}</Typography.Text>
        </Space>
      ),
    },
    {
      title: t("保留天数"),
      dataIndex: "days",
      key: "days",
      width: 120,
      render: (value: number) =>
        value > 0 ? <span>{value}</span> : <span className="muted">{t("不清理")}</span>,
    },
    {
      title: t("启用"),
      dataIndex: "enabled",
      key: "enabled",
      width: 90,
      render: (value: boolean) => (
        <Tag color={value ? "success" : "default"}>{value ? t("开") : t("关")}</Tag>
      ),
    },
    {
      title: t("操作"),
      key: "actions",
      width: 100,
      align: "right",
      render: (_, record) =>
        canManage ? (
          <Button size="small" onClick={() => startEdit(record)}>
            {t("编辑")}
          </Button>
        ) : (
          <Typography.Text type="secondary">{t("只读")}</Typography.Text>
        ),
    },
  ];

  return (
    <>
      <Card size="small" title={t("数据留存")} style={{marginTop: 12}}>
        <Typography.Paragraph type="secondary">
          {t(
            "到期数据由后台循环清理（需要 RETENTION_SWEEP_ENABLED=true）。默认全部关闭；填 0 或关闭开关都表示不清理。审计日志不受这里管辖。",
          )}
        </Typography.Paragraph>
        <Table<RetentionPolicy>
          rowKey="data_class"
          size="small"
          columns={columns}
          dataSource={policies}
          loading={loading}
          pagination={false}
        />
      </Card>

      <Modal
        title={t("编辑留存策略")}
        open={Boolean(editing)}
        width={480}
        onCancel={() => setEditing(null)}
        onOk={() => void save()}
        confirmLoading={saving}
        okText={t("保存")}
        cancelText={t("取消")}
      >
        <div className="ui-dialog-form">
          {formError && <Alert type="error" showIcon message={formError} />}
          <Field label={t("数据类别")}>
            <Typography.Text strong>
              {editing?.label}（{editing?.data_class}）
            </Typography.Text>
          </Field>
          <Field
            label={t("保留天数")}
            extra={
              <small className="muted">
                {t("0 表示不清理；上限 3650 天。到期后由后台循环删除，并写一条 data.delete 审计。")}
              </small>
            }
          >
            <Input
              value={daysText}
              inputMode="numeric"
              onChange={(event) => setDaysText(event.target.value)}
            />
          </Field>
          <Field label={t("启用")}>
            <Switch
              checked={enabled}
              onChange={setEnabled}
              checkedChildren={t("开")}
              unCheckedChildren={t("关")}
            />
          </Field>
        </div>
      </Modal>
    </>
  );
}
