import {useCallback, useEffect, useState} from "react";
import {
  Alert,
  App,
  Button,
  Input,
  Modal,
  Popconfirm,
  Space,
  Switch,
  Table,
  Tag,
  Typography,
} from "../../shared/ui/kit";
import type {TableColumnsType} from "../../shared/ui/kit";
import {ApiError, api} from "../../api";
import type {RuntimeSettingItem} from "../../types";
import {CapabilityDegradations} from "./CapabilityDegradations";
import {usePreferences} from "../../preferences/Preferences";
import {time} from "../../shared/format";

/** 生效值来自哪一层：环境变量压过租户覆盖，租户覆盖压过默认值。 */
const SOURCE_LABEL: Record<string, string> = {
  env: "环境变量",
  tenant: "租户覆盖",
  default: "默认值",
};

function sourceColor(source: string): string {
  return source === "env" ? "processing" : source === "tenant" ? "success" : "default";
}

function formatValue(item: RuntimeSettingItem, value: unknown): string {
  if (value === undefined) return "—";
  if (item.value_type === "bool") return value ? "开启" : "关闭";
  return String(value);
}

/**
 * 租户级运行时配置。
 *
 * 三层来源：显式环境变量 > 租户覆盖（这里改的，热生效）> Settings 默认值。
 * **列表接口本身不返回值**，生效值是另一次 `/effective` 读回来的；
 * 所以界面必须把「来源」显示清楚——否则用户会以为改了没生效，
 * 实际是被运维在环境变量里钉死了。
 */
export function RuntimeSettingsPanel({
  canManage,
  onError,
}: {
  canManage: boolean;
  onError: (error: unknown) => void;
}) {
  const {t, language} = usePreferences();
  const {message} = App.useApp();
  const [items, setItems] = useState<RuntimeSettingItem[]>([]);
  const [values, setValues] = useState<Record<string, unknown>>({});
  const [enabled, setEnabled] = useState<boolean | null>(null);
  const [loading, setLoading] = useState(true);
  const [editing, setEditing] = useState<RuntimeSettingItem | null>(null);
  const [draft, setDraft] = useState("");
  const [draftBool, setDraftBool] = useState(false);
  const [formError, setFormError] = useState("");
  const [saving, setSaving] = useState(false);

  const reload = useCallback(async () => {
    setLoading(true);
    try {
      const list = await api.runtimeSettings();
      setEnabled(list.enabled);
      setItems(list.items);
      if (list.enabled) {
        const effective = await api.runtimeSettingsEffective();
        setValues(Object.fromEntries(effective.items.map((entry) => [entry.key, entry.value])));
      } else {
        setValues({});
      }
    } catch (error) {
      // 开关关着时路由不注册，服务端返回 404：这是「功能未启用」，不是故障。
      if (error instanceof ApiError && error.status === 404) {
        setEnabled(false);
        setItems([]);
        setValues({});
      } else {
        onError(error);
      }
    } finally {
      setLoading(false);
    }
  }, [onError]);

  useEffect(() => {
    void reload();
  }, [reload]);

  function startEdit(item: RuntimeSettingItem) {
    setEditing(item);
    setFormError("");
    const current = values[item.key];
    if (item.value_type === "bool") setDraftBool(Boolean(current));
    else setDraft(current === undefined ? "" : String(current));
  }

  async function save() {
    if (!editing) return;
    let value: number | boolean | string;
    if (editing.value_type === "bool") {
      value = draftBool;
    } else if (editing.value_type === "int" || editing.value_type === "float") {
      const parsed = Number(draft);
      if (draft.trim() === "" || Number.isNaN(parsed)) {
        setFormError(t("请填写数字。"));
        return;
      }
      if (editing.value_type === "int" && !Number.isInteger(parsed)) {
        setFormError(t("这个配置需要整数。"));
        return;
      }
      if (editing.minimum !== null && parsed < editing.minimum) {
        setFormError(t("不能小于 {0}。", editing.minimum));
        return;
      }
      if (editing.maximum !== null && parsed > editing.maximum) {
        setFormError(t("不能大于 {0}。", editing.maximum));
        return;
      }
      value = parsed;
    } else {
      value = draft;
    }
    setSaving(true);
    setFormError("");
    try {
      await api.saveRuntimeSetting(editing.key, value);
      message.success(t("配置已保存，立即生效。"));
      setEditing(null);
      await reload();
    } catch (error) {
      onError(error);
    } finally {
      setSaving(false);
    }
  }

  async function clear(item: RuntimeSettingItem) {
    try {
      await api.clearRuntimeSetting(item.key);
      message.success(t("已恢复为环境变量 / 默认值。"));
      await reload();
    } catch (error) {
      onError(error);
    }
  }

  const columns: TableColumnsType<RuntimeSettingItem> = [
    {
      title: t("配置"),
      dataIndex: "key",
      key: "key",
      render: (_, item) => (
        <div className="runtime-setting-label">
          <strong>{t(item.label)}</strong>
          <small className="muted">{t(item.description)}</small>
          <Typography.Text code type="secondary">
            {item.key}
          </Typography.Text>
        </div>
      ),
    },
    {
      title: t("生效值"),
      key: "value",
      width: 140,
      render: (_, item) => <Typography.Text>{formatValue(item, values[item.key])}</Typography.Text>,
    },
    {
      title: t("来源"),
      dataIndex: "source",
      key: "source",
      width: 110,
      render: (value: string) => <Tag color={sourceColor(value)}>{t(SOURCE_LABEL[value] ?? value)}</Tag>,
    },
    {
      title: t("覆盖"),
      dataIndex: "has_value",
      key: "has_value",
      width: 90,
      render: (value: boolean) => (
        <Tag color={value ? "success" : "default"}>{value ? t("已覆盖") : t("未覆盖")}</Tag>
      ),
    },
    {
      title: "",
      key: "actions",
      width: 170,
      align: "right",
      render: (_, item) => (
        <Space size="small">
          <Button size="small" onClick={() => startEdit(item)} disabled={!canManage || item.source === "env"}>
            {t("编辑")}
          </Button>
          <Popconfirm
            title={t("恢复默认值？")}
            description={t("删除本租户的覆盖，回到环境变量或默认值。")}
            disabled={!canManage || !item.has_value}
            onConfirm={() => void clear(item)}
          >
            <Button size="small" type="text" danger disabled={!canManage || !item.has_value}>
              {t("清除")}
            </Button>
          </Popconfirm>
        </Space>
      ),
    },
  ];

  if (loading)
    return (
      <div role="status" className="muted">
        {t("加载中…")}
      </div>
    );

  if (enabled === false)
    return (
      <div className="runtime-settings-panel">
        <Alert
          type="info"
          showIcon
          message={t("运行时配置管理未启用")}
          description={
            <Space direction="vertical" size={4}>
              <span>{t("在服务端 .env 里设置 RUNTIME_SETTINGS_ENABLED=true 并重启后可用。")}</span>
              <span>{t("写入还需要 SECRETS_KEY（值会加密落库）；只读查看则不需要。")}</span>
              <Typography.Text code>RUNTIME_SETTINGS_ENABLED=true</Typography.Text>
            </Space>
          }
        />
        {/* 配置开关关着，不代表部署能力缺失——照常显示降级快照 */}
        <CapabilityDegradations />
      </div>
    );

  return (
    <div className="runtime-settings-panel">
      <Typography.Paragraph type="secondary">
        {t("这里的值按租户保存、加密落库、改完立即生效。显式环境变量优先级最高，界面盖不过它。")}
      </Typography.Paragraph>
      {!canManage && (
        <Alert
          type="info"
          showIcon
          style={{marginBottom: 12}}
          message={t("当前角色只能查看（修改需要 admin）。")}
        />
      )}
      <Table<RuntimeSettingItem>
        rowKey="key"
        size="small"
        columns={columns}
        dataSource={items}
        pagination={false}
        loading={loading}
        scroll={{x: 760}}
      />

      <CapabilityDegradations />

      <Modal
        open={editing !== null}
        title={editing ? t("编辑：{0}", t(editing.label)) : ""}
        onCancel={() => setEditing(null)}
        onOk={() => void save()}
        confirmLoading={saving}
        okText={t("保存")}
        cancelText={t("取消")}
      >
        {editing && (
          <div className="stack">
            <Typography.Paragraph type="secondary" style={{margin: 0}}>
              {t(editing.description)}
            </Typography.Paragraph>
            <Typography.Text code>{editing.key}</Typography.Text>
            {editing.value_type === "bool" ? (
              <Space>
                <Switch checked={draftBool} onChange={setDraftBool} />
                <span>{draftBool ? t("开启") : t("关闭")}</span>
              </Space>
            ) : (
              <Input
                type={editing.value_type === "int" || editing.value_type === "float" ? "number" : "text"}
                value={draft}
                onChange={(event) => setDraft(event.target.value)}
                step={editing.value_type === "float" ? "any" : undefined}
              />
            )}
            {editing.minimum !== null && editing.maximum !== null && (
              <small className="muted">{t("取值范围：{0} – {1}", editing.minimum, editing.maximum)}</small>
            )}
            {editing.source === "env" && (
              <Alert type="warning" showIcon message={t("这个键被环境变量钉死了，界面改不动。")} />
            )}
            {formError && <Alert type="error" showIcon message={formError} />}
            {editing.updated_at && (
              <small className="muted">
                {t("上次修改：{0}", time(editing.updated_at, language))}
                {editing.updated_by ? ` · ${editing.updated_by}` : ""}
              </small>
            )}
          </div>
        )}
      </Modal>
    </div>
  );
}
