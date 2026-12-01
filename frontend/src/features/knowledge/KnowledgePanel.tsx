import {usePreferences} from "../../preferences/Preferences";
import {useCallback,useEffect,useState} from "react";
import {api} from "../../api";
import type {Agent,KnowledgeBase,KnowledgeDocument,KnowledgeSearchHit,Me} from "../../types";
import {time} from "../../shared/format";

export interface DocumentFocus {
  base: KnowledgeBase;
  document: KnowledgeDocument;
  excerpt: string;
}

export function KnowledgePanel({me,onError,initialFocus}:{
  me:Me|null;onError:(err:unknown)=>void;initialFocus:DocumentFocus|null;
}) {
  const {t,language}=usePreferences();
  const [bases,setBases]=useState<KnowledgeBase[]>([]);
  const [selectedId,setSelectedId]=useState(initialFocus?.base.id ?? "");
  const [focused,setFocused]=useState(initialFocus);
  const [documents,setDocuments]=useState<KnowledgeDocument[]>([]);
  const [hits,setHits]=useState<KnowledgeSearchHit[]>([]);
  const [baseName,setBaseName]=useState("");
  const [baseDescription,setBaseDescription]=useState("");
  const [documentName,setDocumentName]=useState("");
  const [documentContent,setDocumentContent]=useState("");
  const [query,setQuery]=useState("");
  const [searched,setSearched]=useState(false);
  const [busy,setBusy]=useState(false);
  const [loading,setLoading]=useState(true);

  // 知识库的写权限与 Agent 同一档（后端用 write:agents 校验）
  const canWrite = me?.permissions.includes("write:agents") ?? false;
  const shownBases=focused && !bases.some(base=>base.id===focused.base.id)
    ? [focused.base,...bases] : bases;
  const selected=shownBases.find(item=>item.id===selectedId) ?? null;
  const focusedHere=focused?.base.id===selectedId ? focused : null;
  const currentDocuments=documents.filter(item=>item.knowledge_base_id===selectedId);
  const shownDocuments=focusedHere
    ? [focusedHere.document,...currentDocuments.filter(item=>item.id!==focusedHere.document.id)]
    : currentDocuments;

  const reloadBases = useCallback(async () => {
    try { setBases((await api.knowledgeBases()).items); }
    catch(err) { onError(err); }
    finally { setLoading(false); }
  },[onError]);

  const reloadDocuments = useCallback(async (baseId:string) => {
    if(!baseId) { setDocuments([]); return; }
    try { setDocuments((await api.knowledgeDocuments(baseId)).items); }
    catch(err) { onError(err); }
  },[onError]);

  useEffect(()=>{ reloadBases(); },[reloadBases]);
  useEffect(()=>{ reloadDocuments(selectedId); setHits([]); setSearched(false); },[selectedId,reloadDocuments]);

  async function createBase(event:React.FormEvent) {
    event.preventDefault();
    if(!baseName.trim()) return;
    setBusy(true);
    try {
      const created = await api.createKnowledgeBase({name:baseName.trim(), description:baseDescription.trim()});
      setBaseName(""); setBaseDescription("");
      await reloadBases();
      setSelectedId(created.id);
    } catch(err) { onError(err); }
    finally { setBusy(false); }
  }

  async function removeBase(base:KnowledgeBase) {
    setBusy(true);
    try {
      await api.deleteKnowledgeBase(base.id);
      if(focused?.base.id===base.id) setFocused(null);
      if(selectedId===base.id) setSelectedId("");
      await reloadBases();
    } catch(err) { onError(err); }
    finally { setBusy(false); }
  }

  async function uploadFile(event:React.ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    if(!file || !selectedId) return;
    setBusy(true);
    try {
      await api.uploadKnowledgeDocument(selectedId, file);
      await reloadDocuments(selectedId);
      await reloadBases();
    } catch(err) { onError(err); }
    finally { setBusy(false); event.target.value = ""; }
  }

  async function addDocument(event:React.FormEvent) {
    event.preventDefault();
    if(!selectedId || !documentName.trim() || !documentContent.trim()) return;
    setBusy(true);
    try {
      await api.addKnowledgeDocument(selectedId, {name:documentName.trim(), content:documentContent});
      setDocumentName(""); setDocumentContent("");
      await reloadDocuments(selectedId);
      await reloadBases();
    } catch(err) { onError(err); }
    finally { setBusy(false); }
  }

  async function removeDocument(document:KnowledgeDocument) {
    setBusy(true);
    try {
      await api.deleteKnowledgeDocument(selectedId, document.id);
      if(focused?.document.id===document.id) setFocused(null);
      await reloadDocuments(selectedId);
      await reloadBases();
    } catch(err) { onError(err); }
    finally { setBusy(false); }
  }

  async function runSearch(event:React.FormEvent) {
    event.preventDefault();
    if(!selectedId || !query.trim()) return;
    setBusy(true);
    try {
      const result = await api.searchKnowledge(selectedId, query.trim());
      setHits(result.hits);
      setSearched(true);
    } catch(err) { onError(err); }
    finally { setBusy(false); }
  }

  return <div className="layout panel-layout">
    <section className="sessions">
      <h3>{t("新建知识库")}</h3>
      {canWrite
        ? <form className="stack" onSubmit={createBase}>
            <input className="field" value={baseName} onChange={e=>setBaseName(e.target.value)}
              placeholder={t("知识库名称，例如 运维手册")} />
            <input className="field" value={baseDescription} onChange={e=>setBaseDescription(e.target.value)}
              placeholder={t("描述（可选）")} />
            <button className="primary" type="submit" disabled={busy || !baseName.trim()}>{t("创建知识库")}</button>
          </form>
        : <p className="muted">{t("当前角色只读，创建知识库需要 developer。")}</p>}

      <h3>{t("知识库")}</h3>
      {shownBases.map(base=><div key={base.id} className="row">
        <button className={`base-pick ${selectedId===base.id?"active":""}`} onClick={()=>setSelectedId(base.id)}>
          <b>{base.name}</b>
          <small className="muted">{base.chunk_count} {t("块 ·")} {base.embedding_model}</small>
        </button>
        <button className="ghost" disabled={!canWrite || busy} onClick={()=>removeBase(base)}>{t("删除")}</button>
      </div>)}
      {!shownBases.length && <p className="muted">{loading ? t("加载中…") : t("还没有知识库。")}</p>}
    </section>

    <section className="chat">
      <div className="chat-head">
        <div><b>{selected ? selected.name : t("选择知识库")}</b>
          <small>{t("检索单位是块（chunk），不是整篇文档")}</small>
        </div>
        <span>● {me?.role ?? "?"}</span>
      </div>
      <div className="panel-body">
        {selected
          ? <>
            <h3>{t("导入文档")}</h3>
            {canWrite
              ? <form className="stack" onSubmit={addDocument}>
                  <input className="field" value={documentName} onChange={e=>setDocumentName(e.target.value)}
                    placeholder={t("文档名称")} />
                  <textarea className="field" rows={6} value={documentContent} onChange={e=>setDocumentContent(e.target.value)}
                    placeholder={t("粘贴纯文本内容，服务端自动切块并向量化")} />
                  <button className="primary" type="submit" disabled={busy || !documentName.trim() || !documentContent.trim()}>
                    {t("导入文档")}
                  </button>
                </form>
              : <p className="muted">{t("当前角色只读，导入文档需要 developer。")}</p>}
            {canWrite
              ? <div className="upload-box">
                  <label className="check">
                    <span>{t("或上传文件")}</span>
                    <input type="file" accept=".txt,.md,.csv,.log,.html,.htm,.pdf,.docx,.xlsx"
                      onChange={uploadFile} disabled={busy || !selectedId} />
                  </label>
                  <small className="muted">
                    {t("支持 .txt / .md / .csv / .log / .html / .pdf / .docx / .xlsx，单文件上限 5 MB")}
                  </small>
                </div>
              : null}

            <h3>{t("文档")}</h3>
            <table className="table">
              <thead><tr><th>{t("名称")}</th><th>{t("块数")}</th><th>{t("时间")}</th><th></th></tr></thead>
              <tbody>
                {shownDocuments.map(item=><tr key={item.id}
                  className={focusedHere?.document.id===item.id?"search-match":undefined}>
                  <td>{item.name}{focusedHere?.document.id===item.id &&
                    <small className="muted search-excerpt">{t("搜索命中")} · {focusedHere.excerpt}</small>}</td>
                  <td className="muted small">{item.chunk_count}</td>
                  <td className="muted small">{time(item.created_at,language)}</td>
                  <td className="actions">
                    <button className="ghost" disabled={!canWrite || busy} onClick={()=>removeDocument(item)}>{t("删除")}</button>
                  </td>
                </tr>)}
              </tbody>
            </table>
            {!shownDocuments.length && <p className="muted">{loading ? t("加载中…") : t("该知识库还没有文档。")}</p>}

            <h3>{t("检索")}</h3>
            <form className="inline-form" onSubmit={runSearch}>
              <input className="field" value={query} onChange={e=>setQuery(e.target.value)}
                placeholder={t("例如 预算超支怎么办")} />
              <button className="ghost" type="submit" disabled={busy || !query.trim()}>{t("搜索")}</button>
            </form>
            <small className="muted">
              {t("默认按词面覆盖率排序（服务端可切余弦）；命中要求至少共享一个词面特征，同义改写不一定命中。")}
            </small>

            {hits.length>0 && <ul className="feed">
              {hits.map((hit,index)=><li key={`${hit.document}-${hit.seq}-${index}`}>
                <code>{hit.document} #{hit.seq}</code> <span className="muted small">score {hit.score}</span>
                <pre className="payload">{hit.text}</pre>
              </li>)}
            </ul>}
            {searched && !hits.length && <p className="muted">{t("没有命中任何块。")}</p>}
          </>
          : <p className="muted">{t("从左侧选择一个知识库，导入文档并检索。")}</p>}
      </div>
    </section>
  </div>;
}
