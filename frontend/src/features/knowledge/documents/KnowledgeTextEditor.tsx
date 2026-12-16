import {useEffect, useState} from "react";
import {api} from "../../../api";
import {usePreferences} from "../../../preferences/Preferences";
import {Button, Modal} from "@prism/ui";
import {Input} from "@prism/ui";
import type {KnowledgeDocument, KnowledgeDocumentText} from "../../../types";

export function KnowledgeTextEditor({
  document,
  onClose,
  onQueued,
}: {
  document: KnowledgeDocument;
  onClose: () => void;
  onQueued: () => void;
}) {
  const {t} = usePreferences();
  const [published, setPublished] = useState<KnowledgeDocumentText | null>(null);
  const [content, setContent] = useState("");
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const {id, knowledge_base_id: baseId} = document;

  useEffect(() => {
    const controller = new AbortController();
    void api
      .knowledgeDocumentText(baseId, id, controller.signal)
      .then((result) => {
        if (controller.signal.aborted) return;
        setPublished(result);
        setContent(result.draft_content ?? result.content);
      })
      .catch((err) => {
        if (!controller.signal.aborted) setError(err instanceof Error ? err.message : t("无法加载文档正文"));
      });
    return () => controller.abort();
  }, [baseId, id, t]);

  async function save() {
    if (!published || saving || !content.trim() || content === published.content) return;
    setSaving(true);
    setError("");
    try {
      await api.updateKnowledgeDocumentText(baseId, id, content, published.revision);
    } catch (err) {
      setError(err instanceof Error ? err.message : t("无法提交正文更新"));
      setSaving(false);
      return;
    }
    onQueued();
  }

  return (
    <Modal
      footer={null}
      open
      wide
      title={t("编辑正文")}
      closeLabel={t("关闭")}
      closeDisabled={saving}
      onOpenChange={(open) => {
        if (!open && !saving) onClose();
      }}
    >
      <form
        className="ui-dialog-form"
        onSubmit={(event) => {
          event.preventDefault();
          void save();
        }}
      >
        <strong className="knowledge-text-editor-name">{document.name}</strong>
        {error && (
          <div role="alert" className="knowledge-chunk-error">
            {error}
          </div>
        )}
        {!error && !published && <p role="status">{t("加载中…")}</p>}
        {published && (
          <>
            {published.draft_content !== null && published.draft_content !== undefined && (
              <small className="muted">{t("已恢复上次更新失败的正文草稿。")}</small>
            )}
            <label>
              {t("文档正文")}
              <Input.TextArea
                rows={14}
                value={content}
                maxLength={500000}
                disabled={saving}
                onChange={(event) => setContent(event.target.value)}
              />
            </label>
            <small className="muted">
              {t("新索引就绪前仍使用旧正文。更新成功后会替换此前的分块及手动修正。")}
            </small>
            <div className="knowledge-chunk-buttons">
              <Button disabled={saving} onClick={onClose}>
                {t("取消")}
              </Button>
              <Button
                type="submit"
                variant="primary"
                disabled={saving || !content.trim() || content === published.content}
              >
                {t(saving ? "提交中…" : "保存并更新索引")}
              </Button>
            </div>
          </>
        )}
      </form>
    </Modal>
  );
}
