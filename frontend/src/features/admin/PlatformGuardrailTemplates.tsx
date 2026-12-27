import {useCallback, useEffect, useState} from "react";
import {
  Alert,
  App,
  Button,
  Card,
  Empty,
  FormItem,
  Inline,
  Input,
  Modal,
  Popconfirm,
  Switch,
  Table,
  Tag,
  Text,
} from "@prism/ui";
import type {TableColumnsType} from "@prism/ui";
import {api} from "../../api";
import type {GuardrailPolicyInput, GuardrailTemplate, GuardrailTemplateVersion} from "../../types";
import {usePreferences} from "../../preferences/Preferences";

const SAMPLE_POLICIES = JSON.stringify(
  [{name: "示例策略", direction: "input", action: "block", rules: [{name: "示例规则", pattern: "机密"}]}],
  null,
  2,
);

/** 平台超管：内容审核策略模板的在线 CRUD 与版本恢复。 */
export function PlatformGuardrailTemplates({onError}: {onError: (error: unknown) => void}) {
  const {t} = usePreferences();
  const {message} = App.useApp();
  const [templates, setTemplates] = useState<GuardrailTemplate[]>([]);
  const [loading, setLoading] = useState(true);
  const [formOpen, setFormOpen] = useState(false);
  const [editing, setEditing] = useState<GuardrailTemplate | null>(null);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [enabled, setEnabled] = useState(true);
  const [policiesText, setPoliciesText] = useState(SAMPLE_POLICIES);
  const [formError, setFormError] = useState("");
  const [busy, setBusy] = useState(false);
  const [versionsOf, setVersionsOf] = useState<GuardrailTemplate | null>(null);
  const [versions, setVersions] = useState<GuardrailTemplateVersion[]>([]);
  const [versionsLoading, setVersionsLoading] = useState(false);

  const reload = useCallback(async () => {
    setLoading(true);
    try {
      setTemplates((await api.guardrailTemplates()).templates);
    } catch (error) {
      onError(error);
    } finally {
      setLoading(false);
    }
  }, [onError]);

  useEffect(() => {
    void reload();
  }, [reload]);

  function openCreate() {
    setEditing(null);
    setName("");
    setDescription("");
    setEnabled(true);
    setPoliciesText(SAMPLE_POLICIES);
    setFormError("");
    setFormOpen(true);
  }

  function openEdit(template: GuardrailTemplate) {
    setEditing(template);
    setName(template.name);
    setDescription(template.description);
    setEnabled(template.enabled);
    setPoliciesText(JSON.stringify(template.policies, null, 2));
    setFormError("");
    setFormOpen(true);
  }

  async function save() {
    if (!name.trim()) {
      setFormError(t("请填写模板名称。"));
      return;
    }
    let policies: unknown[];
    try {
      const parsed = JSON.parse(policiesText);
      if (!Array.isArray(parsed)) throw new Error("not an array");
      if (parsed.length === 0) {
        setFormError(t("模板策略不能为空。"));
        return;
      }
      policies = parsed;
    } catch {
      setFormError(t("模板策略不是合法 JSON 数组。"));
      return;
    }
    setBusy(true);
    try {
      const payload = {
        name: name.trim(),
        description: description.trim(),
        policies: policies as GuardrailPolicyInput[],
        enabled,
      };
      if (editing) {
        await api.updateGuardrailTemplate(editing.id, payload);
        message.success(t("模板已更新。"));
      } else {
        await api.createGuardrailTemplate(payload);
        message.success(t("模板已创建。"));
      }
      setFormOpen(false);
      await reload();
    } catch (error) {
      onError(error);
    } finally {
      setBusy(false);
    }
  }

  async function remove(template: GuardrailTemplate) {
    try {
      await api.deleteGuardrailTemplate(template.id);
      message.success(t("模板已删除。"));
      await reload();
    } catch (error) {
      onError(error);
    }
  }

  async function openVersions(template: GuardrailTemplate) {
    setVersionsOf(template);
    setVersionsLoading(true);
    try {
      setVersions(await api.guardrailTemplateVersions(template.id));
    } catch (error) {
      onError(error);
    } finally {
      setVersionsLoading(false);
    }
  }

  async function restoreVersion(template: GuardrailTemplate, version: number) {
    try {
      await api.restoreGuardrailTemplateVersion(template.id, version);
      message.success(t("版本已恢复。"));
      setVersionsOf(null);
      await reload();
    } catch (error) {
      onError(error);
    }
  }

  const columns: TableColumnsType<GuardrailTemplate> = [
    {
      title: t("名称"),
      dataIndex: "name",
      key: "name",
      render: (value: string, record) => (
        <Inline size={4}>
          <span>{value}</span>
          {record.is_builtin && <Tag>{t("内置")}</Tag>}
        </Inline>
      ),
    },
    {title: t("版本"), dataIndex: "version", key: "version", width: 70},
    {title: t("策略数"), dataIndex: "policy_count", key: "policy_count", width: 80},
    {
      title: t("启用"),
      dataIndex: "enabled",
      key: "enabled",
      width: 80,
      render: (value: boolean) => <Tag>{value ? t("开") : t("关")}</Tag>,
    },
    {
      title: t("创建时间"),
      dataIndex: "created_at",
      key: "created_at",
      width: 170,
      render: (value: string) => <span className="muted">{new Date(value).toLocaleString()}</span>,
    },
    {
      title: t("操作"),
      key: "actions",
      width: 220,
      align: "right",
      render: (_, record) => (
        <Inline size={4} wrap>
          <Button size="small" onClick={() => openEdit(record)}>
            {t("编辑")}
          </Button>
          <Button size="small" onClick={() => void openVersions(record)}>
            {t("版本")}
          </Button>
          {!record.is_builtin && (
            <Popconfirm
              title={t("删除这个模板？")}
              description={t("删除后不可恢复。")}
              okText={t("删除")}
              cancelText={t("取消")}
              onConfirm={() => void remove(record)}
            >
              <Button size="small" danger>
                {t("删除")}
              </Button>
            </Popconfirm>
          )}
        </Inline>
      ),
    },
  ];

  const versionColumns: TableColumnsType<GuardrailTemplateVersion> = [
    {title: t("版本"), dataIndex: "version", key: "version", width: 80},
    {title: t("名称"), dataIndex: "name", key: "name"},
    {
      title: t("创建时间"),
      dataIndex: "created_at",
      key: "created_at",
      width: 170,
      render: (value: string) => <span className="muted">{new Date(value).toLocaleString()}</span>,
    },
    {
      title: t("操作"),
      key: "actions",
      width: 110,
      align: "right",
      render: (_, record) =>
        versionsOf ? (
          <Popconfirm
            title={t("恢复到这个版本？")}
            description={t("当前模板会生成一个新版本。")}
            okText={t("恢复")}
            cancelText={t("取消")}
            onConfirm={() => void restoreVersion(versionsOf, record.version)}
          >
            <Button size="small">{t("恢复")}</Button>
          </Popconfirm>
        ) : null,
    },
  ];

  return (
    <Card
      size="small"
      title={t("策略模板")}
      extra={
        <Button type="primary" onClick={openCreate}>
          {t("新建模板")}
        </Button>
      }
    >
      <Table<GuardrailTemplate>
        rowKey="id"
        size="small"
        columns={columns}
        dataSource={templates}
        loading={loading}
        pagination={false}
        scroll={{x: 860}}
        locale={{
          emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t("还没有模板。")} />,
        }}
      />

      <Modal
        title={editing ? t("编辑模板") : t("新建模板")}
        open={formOpen}
        width={680}
        onCancel={() => setFormOpen(false)}
        onOk={() => void save()}
        confirmLoading={busy}
        okText={t("保存")}
        cancelText={t("取消")}
      >
        <div className="ui-dialog-form">
          {formError && <Alert type="error" showIcon message={formError} />}
          <FormItem label={t("模板名称")}>
            <Input maxLength={80} value={name} onChange={(event) => setName(event.target.value)} />
          </FormItem>
          <FormItem label={t("模板说明")}>
            <Input
              maxLength={500}
              value={description}
              onChange={(event) => setDescription(event.target.value)}
            />
          </FormItem>
          <FormItem label={t("启用")}>
            <Switch
              checked={enabled}
              onChange={setEnabled}
              checkedChildren={t("开")}
              unCheckedChildren={t("关")}
            />
          </FormItem>
          <FormItem label={t("模板策略（JSON 数组）")}>
            <Input.TextArea
              rows={14}
              value={policiesText}
              spellCheck={false}
              style={{fontFamily: "ui-monospace, monospace", fontSize: 12}}
              onChange={(event) => {
                setPoliciesText(event.target.value);
                setFormError("");
              }}
            />
          </FormItem>
        </div>
      </Modal>

      <Modal
        title={t("版本历史")}
        open={Boolean(versionsOf)}
        width={640}
        footer={null}
        onCancel={() => setVersionsOf(null)}
      >
        <div className="ui-dialog-form">
          <Text type="secondary">{versionsOf?.name}</Text>
          <Table<GuardrailTemplateVersion>
            rowKey="id"
            size="small"
            columns={versionColumns}
            dataSource={versions}
            loading={versionsLoading}
            pagination={false}
            locale={{
              emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t("还没有版本。")} />,
            }}
          />
          <Inline>
            <Button onClick={() => setVersionsOf(null)}>{t("关闭")}</Button>
          </Inline>
        </div>
      </Modal>
    </Card>
  );
}
