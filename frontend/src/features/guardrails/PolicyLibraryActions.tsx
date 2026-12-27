import {useState} from "react";
import {Alert, App, Button, Empty, Inline, Input, Modal, Popconfirm, Table, Text, Upload} from "@prism/ui";
import type {TableColumnsType} from "@prism/ui";
import {api} from "../../api";
import type {GuardrailPolicyImport, GuardrailPolicySnapshotRead, GuardrailTemplate} from "../../types";
import {usePreferences} from "../../preferences/Preferences";

/**
 * 策略库操作：导入/导出、平台模板、版本快照。
 *
 * 这些动作都通过 API 完成，成功后调用 onChanged 让父组件刷新策略表。
 * 没有写权限（canManage=false）时只允许导出与查看。
 */
export function PolicyLibraryActions({
  canManage,
  onChanged,
  onError,
}: {
  canManage: boolean;
  onChanged: () => void | Promise<void>;
  onError: (error: unknown) => void;
}) {
  const {t} = usePreferences();
  const {message} = App.useApp();
  const [transferOpen, setTransferOpen] = useState(false);
  const [documentText, setDocumentText] = useState("");
  const [transferBusy, setTransferBusy] = useState(false);
  const [templatesOpen, setTemplatesOpen] = useState(false);
  const [templates, setTemplates] = useState<GuardrailTemplate[]>([]);
  const [templatesLoading, setTemplatesLoading] = useState(false);
  const [templatesBusy, setTemplatesBusy] = useState(false);
  const [snapshotsOpen, setSnapshotsOpen] = useState(false);
  const [snapshots, setSnapshots] = useState<GuardrailPolicySnapshotRead[]>([]);
  const [snapshotsLoading, setSnapshotsLoading] = useState(false);
  const [snapshotsBusy, setSnapshotsBusy] = useState(false);
  const [snapshotNote, setSnapshotNote] = useState("");

  async function exportPolicies() {
    setTransferBusy(true);
    try {
      const document = await api.guardrailExport();
      setDocumentText(JSON.stringify(document, null, 2));
    } catch (error) {
      onError(error);
    } finally {
      setTransferBusy(false);
    }
  }

  function downloadDocument() {
    if (!documentText.trim()) return;
    const blob = new Blob([documentText], {type: "application/json"});
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = "guardrails-policies.json";
    document.body.appendChild(link);
    link.click();
    link.remove();
    // 立刻 revoke 会让部分浏览器来不及开始下载，延后一点再回收。
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  async function readDocumentFile(file: File) {
    try {
      setDocumentText(await file.text());
    } catch (error) {
      onError(error);
    }
  }

  async function importPolicies() {
    let parsed: GuardrailPolicyImport;
    try {
      parsed = JSON.parse(documentText) as GuardrailPolicyImport;
    } catch {
      onError(new Error(t("导入文档不是合法 JSON。")));
      return;
    }
    if (!parsed || !Array.isArray(parsed.policies)) {
      onError(new Error(t("导入文档缺少 policies 数组。")));
      return;
    }
    setTransferBusy(true);
    try {
      await api.guardrailImport({...parsed, format_version: parsed.format_version ?? 1});
      message.success(t("策略已导入。"));
      await onChanged();
    } catch (error) {
      onError(error);
    } finally {
      setTransferBusy(false);
    }
  }

  async function openTemplates() {
    setTemplatesOpen(true);
    setTemplatesLoading(true);
    try {
      const result = await api.guardrailTemplates();
      setTemplates(result.templates);
    } catch (error) {
      onError(error);
    } finally {
      setTemplatesLoading(false);
    }
  }

  async function applyTemplate(template: GuardrailTemplate) {
    setTemplatesBusy(true);
    try {
      await api.applyGuardrailTemplate(template.id);
      message.success(t("模板已应用。"));
      await onChanged();
    } catch (error) {
      onError(error);
    } finally {
      setTemplatesBusy(false);
    }
  }

  async function openSnapshots() {
    setSnapshotsOpen(true);
    setSnapshotsLoading(true);
    try {
      setSnapshots(await api.guardrailSnapshots());
    } catch (error) {
      onError(error);
    } finally {
      setSnapshotsLoading(false);
    }
  }

  async function loadSnapshots() {
    setSnapshotsLoading(true);
    try {
      setSnapshots(await api.guardrailSnapshots());
    } catch (error) {
      onError(error);
    } finally {
      setSnapshotsLoading(false);
    }
  }

  async function createSnapshot() {
    setSnapshotsBusy(true);
    try {
      await api.createGuardrailSnapshot(snapshotNote.trim());
      message.success(t("快照已创建。"));
      setSnapshotNote("");
      await loadSnapshots();
    } catch (error) {
      onError(error);
    } finally {
      setSnapshotsBusy(false);
    }
  }

  async function restoreSnapshot(snapshot: GuardrailPolicySnapshotRead) {
    setSnapshotsBusy(true);
    try {
      await api.restoreGuardrailSnapshot(snapshot.id);
      message.success(t("策略已恢复到该快照。"));
      await loadSnapshots();
      await onChanged();
    } catch (error) {
      onError(error);
    } finally {
      setSnapshotsBusy(false);
    }
  }

  const templateColumns: TableColumnsType<GuardrailTemplate> = [
    {title: t("名称"), dataIndex: "name", key: "name"},
    {title: t("说明"), dataIndex: "description", key: "description"},
    {title: t("策略数"), dataIndex: "policy_count", key: "policy_count", width: 80},
    {
      title: t("操作"),
      key: "actions",
      width: 110,
      align: "right",
      render: (_, record) => (
        <Button
          size="small"
          disabled={!canManage}
          loading={templatesBusy}
          onClick={() => void applyTemplate(record)}
        >
          {t("应用模板")}
        </Button>
      ),
    },
  ];

  const snapshotColumns: TableColumnsType<GuardrailPolicySnapshotRead> = [
    {title: t("版本"), dataIndex: "version", key: "version", width: 80},
    {
      title: t("备注"),
      dataIndex: "note",
      key: "note",
      render: (value: string) => value || "—",
    },
    {title: t("策略数"), dataIndex: "policy_count", key: "policy_count", width: 80},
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
        canManage ? (
          <Popconfirm
            title={t("恢复到这个快照？")}
            description={t("当前全部策略会被该快照覆盖。")}
            okText={t("恢复")}
            cancelText={t("取消")}
            onConfirm={() => void restoreSnapshot(record)}
          >
            <Button size="small" danger>
              {t("恢复")}
            </Button>
          </Popconfirm>
        ) : (
          <Text type="secondary">{t("只读")}</Text>
        ),
    },
  ];

  return (
    <Inline size={4} wrap>
      <Button size="small" onClick={() => setTransferOpen(true)}>
        {t("导入 / 导出")}
      </Button>
      <Button size="small" onClick={() => void openTemplates()}>
        {t("策略模板")}
      </Button>
      <Button size="small" onClick={() => void openSnapshots()}>
        {t("版本快照")}
      </Button>

      <Modal
        title={t("导入 / 导出策略")}
        open={transferOpen}
        width={720}
        footer={null}
        onCancel={() => setTransferOpen(false)}
      >
        <div className="ui-dialog-form">
          {!canManage && (
            <Alert type="info" showIcon message={t("当前角色只能导出策略；导入需要 write:policy 权限。")} />
          )}
          <Input.TextArea
            rows={14}
            value={documentText}
            spellCheck={false}
            style={{fontFamily: "ui-monospace, monospace", fontSize: 12}}
            placeholder={t("点击「导出当前策略」，或粘贴策略 JSON。")}
            onChange={(event) => setDocumentText(event.target.value)}
          />
          <Inline wrap>
            <Button loading={transferBusy} onClick={() => void exportPolicies()}>
              {t("导出当前策略")}
            </Button>
            <Upload
              accept=".json,application/json"
              multiple={false}
              showUploadList={false}
              disabled={transferBusy}
              onFiles={(files) => {
                const file = files[0];
                if (file) void readDocumentFile(file);
              }}
            >
              <Button size="small" disabled={transferBusy}>
                {t("从文件读取")}
              </Button>
            </Upload>
            <Button disabled={!documentText.trim()} onClick={downloadDocument}>
              {t("下载 JSON")}
            </Button>
            <Button
              type="primary"
              disabled={!canManage || !documentText.trim()}
              loading={transferBusy}
              onClick={() => void importPolicies()}
            >
              {t("导入策略")}
            </Button>
            <Button onClick={() => setTransferOpen(false)}>{t("取消")}</Button>
          </Inline>
        </div>
      </Modal>

      <Modal
        title={t("策略模板")}
        open={templatesOpen}
        width={720}
        footer={null}
        onCancel={() => setTemplatesOpen(false)}
      >
        <div className="ui-dialog-form">
          <Text type="secondary">{t("模板是平台预置的策略组合；应用后成为本租户策略，可继续修改。")}</Text>
          <Table<GuardrailTemplate>
            rowKey="id"
            size="small"
            columns={templateColumns}
            dataSource={templates}
            loading={templatesLoading}
            pagination={false}
            locale={{
              emptyText: (
                <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t("没有可用的策略模板。")} />
              ),
            }}
          />
          <Inline>
            <Button onClick={() => setTemplatesOpen(false)}>{t("关闭")}</Button>
          </Inline>
        </div>
      </Modal>

      <Modal
        title={t("版本快照")}
        open={snapshotsOpen}
        width={720}
        footer={null}
        onCancel={() => setSnapshotsOpen(false)}
      >
        <div className="ui-dialog-form">
          <Inline wrap>
            <Input
              value={snapshotNote}
              maxLength={200}
              disabled={!canManage}
              placeholder={t("快照备注（可选）")}
              onChange={(event) => setSnapshotNote(event.target.value)}
            />
            <Button
              type="primary"
              disabled={!canManage}
              loading={snapshotsBusy}
              onClick={() => void createSnapshot()}
            >
              {t("创建快照")}
            </Button>
          </Inline>
          <Table<GuardrailPolicySnapshotRead>
            rowKey="id"
            size="small"
            columns={snapshotColumns}
            dataSource={snapshots}
            loading={snapshotsLoading}
            pagination={false}
            locale={{
              emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t("还没有快照。")} />,
            }}
          />
          <Inline>
            <Button onClick={() => setSnapshotsOpen(false)}>{t("关闭")}</Button>
          </Inline>
        </div>
      </Modal>
    </Inline>
  );
}
