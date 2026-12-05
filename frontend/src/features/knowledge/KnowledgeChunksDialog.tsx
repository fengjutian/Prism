import {useEffect, useState} from "react";
import {ListTree, Pencil} from "lucide-react";
import {api} from "../../api";
import {usePreferences} from "../../preferences/Preferences";
import {Dialog} from "../../shared/ui/controls";
import {Button, Input} from "../../shared/ui/kit";
import type {KnowledgeChunk, KnowledgeDocument, Page} from "../../types";

const pageSize = 20;
const maxChunkLength = 16000;

export function KnowledgeChunksDialog({
  document,
  canWrite,
  onClose,
}: {
  document: KnowledgeDocument;
  canWrite: boolean;
  onClose: () => void;
}) {
  const {t} = usePreferences();
  const [offset, setOffset] = useState(0);
  const [page, setPage] = useState<Page<KnowledgeChunk> | null>(null);
  const [refresh, setRefresh] = useState(0);
  const [error, setError] = useState("");
  const [draft, setDraft] = useState<{chunk: KnowledgeChunk; text: string} | null>(null);
  const [saving, setSaving] = useState(false);
  const {id, knowledge_base_id: baseId} = document;

  // biome-ignore lint/correctness/useExhaustiveDependencies: refresh 是编辑后的重新拉取信号
  useEffect(() => {
    const controller = new AbortController();
    setPage(null);
    setError("");
    void api
      .knowledgeDocumentChunks(baseId, id, offset, pageSize, controller.signal)
      .then((result) => {
        if (!controller.signal.aborted) setPage(result);
      })
      .catch((err) => {
        if (!controller.signal.aborted) setError(err instanceof Error ? err.message : t("无法加载文档片段"));
      });
    return () => controller.abort();
  }, [baseId, id, offset, refresh, t]);

  async function save() {
    const text = draft?.text.trim();
    if (!draft || !text || saving) return;
    setSaving(true);
    setError("");
    try {
      const updated = await api.correctKnowledgeChunk(baseId, id, draft.chunk.id, text);
      setPage(
        (current) =>
          current && {
            ...current,
            items: current.items.map((chunk) => (chunk.id === draft.chunk.id ? updated : chunk)),
          },
      );
      setDraft(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : t("无法保存文档片段"));
    } finally {
      setSaving(false);
    }
  }

  return (
    <Dialog
      open
      wide
      title={t("文档分块")}
      closeLabel={t("关闭")}
      closeDisabled={saving}
      onOpenChange={(open) => {
        if (!open && !saving) onClose();
      }}
    >
      <section className="knowledge-chunk-preview">
        <div className="knowledge-chunk-heading">
          <ListTree size={17} aria-hidden="true" />
          <strong>{document.name}</strong>
        </div>
        {error && (
          <div role="alert" className="knowledge-chunk-error">
            {error}
            <Button
              size="small"
              disabled={saving}
              onClick={() => {
                setDraft(null);
                setRefresh((value) => value + 1);
              }}
            >
              {t("重新加载")}
            </Button>
          </div>
        )}
        {!error && !page && <p role="status">{t("加载中…")}</p>}
        {page?.total === 0 && <p>{t("该文档暂无索引片段。")}</p>}
        {page?.items.map((chunk) => (
          <article className="knowledge-chunk-item" key={chunk.id}>
            <div className="knowledge-chunk-heading">
              <strong>{t("片段 {0}", chunk.seq + 1)}</strong>
              {chunk.page_number && <small className="muted">{t("第 {0} 页", chunk.page_number)}</small>}
              {canWrite && draft?.chunk.id !== chunk.id && (
                <Button
                  size="small"
                  type="text"
                  disabled={!!draft || saving}
                  icon={<Pencil size={14} aria-hidden="true" />}
                  onClick={() => {
                    setError("");
                    setDraft({chunk, text: chunk.text});
                  }}
                >
                  {t("修正片段")}
                </Button>
              )}
            </div>
            {draft?.chunk.id === chunk.id ? (
              <form
                className="knowledge-chunk-form"
                onSubmit={(event) => {
                  event.preventDefault();
                  void save();
                }}
              >
                <small className="muted">{t("修正只影响当前索引；替换文档或重新解析会覆盖修正。")}</small>
                <Input.TextArea
                  aria-label={t("片段正文")}
                  rows={5}
                  value={draft.text}
                  maxLength={maxChunkLength}
                  disabled={saving}
                  onChange={(event) => setDraft({...draft, text: event.target.value})}
                />
                <div className="knowledge-chunk-buttons">
                  <Button size="small" disabled={saving} onClick={() => setDraft(null)}>
                    {t("取消")}
                  </Button>
                  <Button
                    size="small"
                    type="primary"
                    htmlType="submit"
                    loading={saving}
                    disabled={!draft.text.trim() || draft.text.trim() === chunk.text}
                  >
                    {t("保存修正")}
                  </Button>
                </div>
              </form>
            ) : (
              <pre className="knowledge-chunk-text">{chunk.text}</pre>
            )}
          </article>
        ))}
        {!!page?.total && (
          <div className="knowledge-chunk-pagination">
            <small className="muted">
              {t("第 {0}–{1} 条，共 {2} 条", page.offset + 1, page.offset + page.items.length, page.total)}
            </small>
            <div className="knowledge-chunk-buttons">
              <Button
                size="small"
                disabled={!offset || !!draft || saving}
                onClick={() => setOffset(Math.max(0, offset - pageSize))}
              >
                {t("上一页")}
              </Button>
              <Button
                size="small"
                disabled={offset + pageSize >= page.total || !!draft || saving}
                onClick={() => setOffset(offset + pageSize)}
              >
                {t("下一页")}
              </Button>
            </div>
          </div>
        )}
      </section>
    </Dialog>
  );
}
