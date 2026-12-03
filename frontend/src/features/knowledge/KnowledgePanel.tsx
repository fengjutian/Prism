import {useCallback,useEffect,useState} from "react";
import {
  Button, Card, Empty, Input, List, Space, Table, Tag, Typography, Upload,
} from "../../shared/ui/kit";
import type {TableColumnsType, UploadProps} from "../../shared/ui/kit";
import {Upload as UploadIcon} from "lucide-react";
import {ArrowLeft, Plus} from "lucide-react";
import {api} from "../../api";
import type {KnowledgeBase,KnowledgeDocument,KnowledgeSearchHit,Me} from "../../types";
import {time} from "../../shared/format";
import {usePreferences} from "../../preferences/Preferences";
import {Button as UiButton, Dialog, Input as UiInput, Table as UiTable} from "../../shared/ui/controls";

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
  const [activeTab,setActiveTab]=useState(initialFocus?"documents":"bases");
  const [createOpen,setCreateOpen]=useState(false);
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
  const canWrite=me?.permissions.includes("write:agents") ?? false;
  const shownBases=focused && !bases.some(base=>base.id===focused.base.id)
    ? [focused.base,...bases] : bases;
  const selected=shownBases.find(item=>item.id===selectedId) ?? null;
  const focusedHere=focused?.base.id===selectedId ? focused : null;
  const currentDocuments=documents.filter(item=>item.knowledge_base_id===selectedId);
  const shownDocuments=focusedHere
    ? [focusedHere.document,...currentDocuments.filter(item=>item.id!==focusedHere.document.id)]
    : currentDocuments;

  const reloadBases=useCallback(async()=>{
    try { setBases((await api.knowledgeBases()).items); }
    catch(err) { onError(err); }
    finally { setLoading(false); }
  },[onError]);

  const reloadDocuments=useCallback(async (baseId:string)=>{
    if(!baseId) { setDocuments([]); return; }
    try { setDocuments((await api.knowledgeDocuments(baseId)).items); }
    catch(err) { onError(err); }
  },[onError]);

  useEffect(()=>{ void reloadBases(); },[reloadBases]);
  useEffect(()=>{
    if(!initialFocus) return;
    setFocused(initialFocus);
    setSelectedId(initialFocus.base.id);
    setActiveTab("documents");
  },[initialFocus]);
  useEffect(()=>{ void reloadDocuments(selectedId); setHits([]); setSearched(false); },[selectedId,reloadDocuments]);

  async function createBase() {
    if(!canWrite||busy||!baseName.trim()) return;
    setBusy(true);
    try {
      const created=await api.createKnowledgeBase({name:baseName.trim(),description:baseDescription.trim()});
      setBaseName(""); setBaseDescription("");
      setCreateOpen(false);
      await reloadBases();
      setSelectedId(created.id);
      setActiveTab("documents");
    } catch(err) { onError(err); }
    finally { setBusy(false); }
  }

  async function removeBase(base:KnowledgeBase) {
    setBusy(true);
    try {
      await api.deleteKnowledgeBase(base.id);
      if(focused?.base.id===base.id) setFocused(null);
      if(selectedId===base.id) {
        setSelectedId("");
        setActiveTab("bases");
      }
      await reloadBases();
    } catch(err) { onError(err); }
    finally { setBusy(false); }
  }

  async function uploadFile(file:File) {
    if(!selectedId) return;
    setBusy(true);
    try {
      await api.uploadKnowledgeDocument(selectedId,file);
      await reloadDocuments(selectedId);
      await reloadBases();
    } catch(err) { onError(err); }
    finally { setBusy(false); }
  }

  async function addDocument() {
    if(!selectedId||!documentName.trim()||!documentContent.trim()) return;
    setBusy(true);
    try {
      await api.addKnowledgeDocument(selectedId,{name:documentName.trim(),content:documentContent});
      setDocumentName(""); setDocumentContent("");
      await reloadDocuments(selectedId);
      await reloadBases();
    } catch(err) { onError(err); }
    finally { setBusy(false); }
  }

  async function removeDocument(document:KnowledgeDocument) {
    setBusy(true);
    try {
      await api.deleteKnowledgeDocument(selectedId,document.id);
      if(focused?.document.id===document.id) setFocused(null);
      await reloadDocuments(selectedId);
      await reloadBases();
    } catch(err) { onError(err); }
    finally { setBusy(false); }
  }

  /** 重新排队索引：失败的任务会用同一份原件重试。 */
  async function reindexDocument(document:KnowledgeDocument) {
    if(!selectedId) return;
    setBusy(true);
    try {
      await api.reindexKnowledgeDocument(selectedId,document.id);
      await reloadDocuments(selectedId);
    } catch(err) { onError(err); }
    finally { setBusy(false); }
  }

  async function runSearch() {
    if(!selectedId||!query.trim()) return;
    setBusy(true);
    try {
      const result=await api.searchKnowledge(selectedId,query.trim());
      setHits(result.hits);
      setSearched(true);
    } catch(err) { onError(err); }
    finally { setBusy(false); }
  }

  const uploadProps:UploadProps={
    accept:".txt,.md,.csv,.log,.html,.htm,.pdf,.docx,.xlsx,.png,.jpg,.jpeg,.tif,.tiff,.bmp",
    multiple:false, showUploadList:false, disabled:!canWrite||busy||!selectedId,
    beforeUpload:(file)=>{ void uploadFile(file as File); return false; },
  };

  // 有文档还在排队时轮询刷新——后台索引完成前，状态列得自己更新。
  const hasPending=shownDocuments.some(item=>item.index_status==="pending");
  useEffect(()=>{
    if(!selectedId||!hasPending) return;
    const timer=setInterval(()=>{ void reloadDocuments(selectedId); },2000);
    return ()=>clearInterval(timer);
  },[selectedId,hasPending,reloadDocuments]);

  const columns:TableColumnsType<KnowledgeDocument>=[
    {title:t("名称"),dataIndex:"name",key:"name",
      render:(value:string,item)=><div className="skill-cell">
        <Typography.Text>{value}</Typography.Text>
        {focusedHere?.document.id===item.id&&
          <Typography.Text type="secondary">{t("搜索命中")} · {focusedHere.excerpt}</Typography.Text>}
        {item.index_status==="failed"&&item.index_error&&
          <Typography.Text type="danger" style={{fontSize:12}}>{item.index_error}</Typography.Text>}
      </div>},
    {title:t("状态"),key:"index_status",width:96,
      render:(_,item)=>{
        const status=item.index_status ?? "ready";
        if(status==="pending") return <Tag color="processing">{t("索引中")}</Tag>;
        if(status==="failed") return <Tag color="error">{t("索引失败")}</Tag>;
        return <Tag color="success">{t("可检索")}</Tag>;
      }},
    {title:t("块数"),dataIndex:"chunk_count",key:"chunk_count",width:80},
    {title:t("时间"),dataIndex:"created_at",key:"created_at",width:170,
      render:(value:string)=><Typography.Text type="secondary">{time(value,language)}</Typography.Text>},
    {title:"",key:"actions",width:140,align:"right",
      render:(_,item)=><Space size={0}>
        {item.index_status==="failed"&&<Button type="text" size="small"
          disabled={!canWrite||busy}
          onClick={()=>void reindexDocument(item)}>{t("重试")}</Button>}
        <Button type="text" danger size="small" disabled={!canWrite||busy}
          onClick={()=>void removeDocument(item)}>{t("删除")}</Button>
      </Space>},
  ];

  return <div className="workspace-page">
    {activeTab==="bases" || !selected ? <section className="knowledge-list-panel">
      {canWrite&&<div className="knowledge-list-toolbar">
        <UiButton variant="primary" onClick={()=>setCreateOpen(true)}>
          <Plus className="workspace-tab-icon" aria-hidden="true"/>{t("新建知识库")}
        </UiButton>
      </div>}
      <UiTable aria-label={t("知识库")} aria-busy={loading}>
        <thead><tr>{["知识库名称","描述（可选）","块数","嵌入模型","操作"].map((label)=>
          <th key={label} scope="col">{t(label)}</th>)}</tr></thead>
        <tbody>
          {shownBases.map((base)=><tr key={base.id}>
            <td><UiButton variant="link" onClick={()=>{
              setSelectedId(base.id);
              setActiveTab("documents");
            }}>{base.name}</UiButton></td>
            <td>{base.description || "—"}</td>
            <td>{base.chunk_count}</td>
            <td>{base.embedding_model}</td>
            <td><UiButton variant="danger" disabled={!canWrite||busy}
              onClick={()=>void removeBase(base)}>{t("删除")}</UiButton></td>
          </tr>)}
          {!shownBases.length&&<tr><td colSpan={5}>{t(loading?"加载中…":"还没有知识库。")}</td></tr>}
        </tbody>
      </UiTable>
    </section> : <Card size="small"
        title={<Space>
          <Button type="text" aria-label={t("知识库")} icon={<ArrowLeft className="workspace-tab-icon"/>}
            onClick={()=>setActiveTab("bases")}/>
          {selected.name}
        </Space>}
        extra={<Typography.Text type="secondary">{t("检索单位是块（chunk），不是整篇文档")}</Typography.Text>}>
        {selected ? <>
          <Typography.Title level={5}>{t("导入文档")}</Typography.Title>
          {canWrite
            ? <div className="stack">
              <Input value={documentName} onChange={(event)=>setDocumentName(event.target.value)}
                placeholder={t("文档名称")}/>
              <Input.TextArea rows={6} value={documentContent}
                onChange={(event)=>setDocumentContent(event.target.value)}
                placeholder={t("粘贴纯文本内容，服务端自动切块并向量化")}/>
              <Button type="primary" disabled={busy||!documentName.trim()||!documentContent.trim()}
                onClick={()=>void addDocument()}>{t("导入文档")}</Button>
            </div>
            : <Typography.Text type="secondary">{t("当前角色只读，导入文档需要 developer。")}</Typography.Text>}

          {canWrite&&<div className="upload-row">
            <Upload {...uploadProps}>
              <Button icon={<UploadIcon size={16}/>} loading={busy}>{t("上传文件")}</Button>
            </Upload>
            <small className="muted">
              {t("支持 .txt / .md / .csv / .log / .html / .pdf / .docx / .xlsx / 图片，单文件上限 5 MB")}
            </small>
            <small className="muted">
              {t("文件上传后由服务端后台解析并索引，完成前状态显示「索引中」；扫描件需要服务端配置 OCR 引擎。")}
            </small>
          </div>}

          <Typography.Title level={5} style={{marginTop:18}}>{t("文档")}</Typography.Title>
          <Table<KnowledgeDocument> rowKey="id" size="small" columns={columns}
            dataSource={shownDocuments} loading={loading} pagination={false} scroll={{x:480}}
            rowClassName={(item)=>focusedHere?.document.id===item.id?"search-match":""}
            locale={{emptyText:<Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t("该知识库还没有文档。")}/>}}/>

          <Typography.Title level={5} style={{marginTop:18}}>{t("检索")}</Typography.Title>
          <Input.Search value={query} allowClear
            placeholder={t("例如 预算超支怎么办")}
            enterButton={t("搜索")} loading={busy}
            onChange={(event)=>setQuery(event.target.value)}
            onSearch={()=>void runSearch()}/>
          <Typography.Paragraph type="secondary" style={{marginTop:8}}>
            {t("默认按词面覆盖率排序（服务端可切余弦）；命中要求至少共享一个词面特征，同义改写不一定命中。")}
          </Typography.Paragraph>

          {hits.length>0&&<List size="small" className="knowledge-hits" dataSource={hits}
            header={<Typography.Text strong>{t("命中")}</Typography.Text>}
            renderItem={(hit,index)=><List.Item key={`${hit.document}-${hit.seq}-${index}`}>
              <div>
                <Space size={8}>
                  <Typography.Text code>{hit.document} #{hit.seq}</Typography.Text>
                  <Typography.Text type="secondary">score {hit.score}</Typography.Text>
                </Space>
                <pre className="payload">{hit.text}</pre>
              </div>
            </List.Item>}/>}
          {searched&&!hits.length&&<Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t("没有命中任何块。")}/>}
        </> : null}
      </Card>}
    {canWrite&&<Dialog open={createOpen} title={t("新建知识库")} closeLabel={t("关闭")} closeDisabled={busy}
      onOpenChange={(open)=>{ if(!busy) setCreateOpen(open); }}>
      <form className="ui-dialog-form" onSubmit={(event)=>{ event.preventDefault(); void createBase(); }}>
        <label>{t("知识库名称")}
          <UiInput value={baseName} onChange={(event)=>setBaseName(event.target.value)}
            placeholder={t("知识库名称，例如 运维手册")} required/>
        </label>
        <label>{t("描述（可选）")}
          <UiInput value={baseDescription} onChange={(event)=>setBaseDescription(event.target.value)}/>
        </label>
        <div className="ui-dialog-actions">
          <UiButton disabled={busy} onClick={()=>setCreateOpen(false)}>{t("取消")}</UiButton>
          <UiButton type="submit" variant="primary" disabled={busy||!baseName.trim()}>
            {t("创建知识库")}
          </UiButton>
        </div>
      </form>
    </Dialog>}
  </div>;
}
