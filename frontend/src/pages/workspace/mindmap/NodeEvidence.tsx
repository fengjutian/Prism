import {Button, Modal} from "@prism/ui";
import {useState} from "react";
import {api} from "../../../api";
import {usePreferences} from "../../../preferences/Preferences";
import type {KnowledgePassage, MessageCitation} from "../../../types";
import type {Topic} from "./model";

export function NodeEvidence({node}: {node: Topic}) {
  const {t} = usePreferences();
  const [source, setSource] = useState<MessageCitation>();
  const [items, setItems] = useState<KnowledgePassage[]>();
  const [busy, setBusy] = useState(false);
  async function show(ref: MessageCitation) {
    setSource(ref);
    setItems(undefined);
    setBusy(true);
    try {
      const data = await api.knowledgePassages(ref.base_id, ref.document_id, ref.seq, ref.chunk_id);
      setItems(data);
    } catch {
      setItems([]);
    } finally {
      setBusy(false);
    }
  }
  if (!node.contributors?.length && !node.sources?.length) return null;
  return (
    <div className="mm-evidence">
      {node.contributors?.length && <small>{t("贡献专家：{0}", node.contributors.join(", "))}</small>}
      {!node.sources?.length && <small>{t("专家建议，未关联知识库原文")}</small>}
      {node.sources?.map((ref) => (
        <Button
          key={JSON.stringify([ref.base_id, ref.document_id, ref.chunk_id, ref.label])}
          size="small"
          disabled={busy}
          onClick={() => void show(ref)}
        >
          {t("查看来源：{0} · 段落 {1}", ref.document, ref.seq)}
        </Button>
      ))}
      {source && (
        <Modal open title={source.document} footer={null} width={720} onCancel={() => setSource(undefined)}>
          {busy ? (
            <p>{t("加载中…")}</p>
          ) : items?.some((item) => item.seq === source.seq) ? (
            <div className="mm-passages">
              {items.map((item) => (
                <section key={item.seq} data-current={source.seq === item.seq}>
                  <strong>{t("段落 {0}", item.seq)}</strong>
                  {item.page_number != null && <small>{t("第 {0} 页", item.page_number)}</small>}
                  <p>{item.text}</p>
                </section>
              ))}
            </div>
          ) : (
            <p role="alert">{t("原文不可用，可能已更新或无访问权限。")}</p>
          )}
        </Modal>
      )}
    </div>
  );
}
