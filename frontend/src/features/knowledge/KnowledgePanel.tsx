import {UnstyledButton} from "@prism/ui";
import {Collapsible, CollapsibleContent, CollapsibleTrigger} from "@prism/ui";
import {useCallback, useEffect, useRef, useState} from "react";
import {usePolling} from "@shared/hooks/usePolling";
import {useNavigate} from "react-router-dom";
import {Drawer, Empty, Pagination, Table, Tag, Text, Upload} from "@prism/ui";
import type {TableColumnsType, UploadProps} from "@prism/ui";
import {Upload as UploadIcon} from "lucide-react";
import {
  Database,
  DatabaseZap,
  FilePenLine,
  Files,
  FolderInput,
  FolderOpen,
  FolderPlus,
  ListTree,
  Network,
  Pencil,
  Plus,
  RefreshCw,
  RotateCcw,
  Search,
  Tags,
  Trash2,
} from "lucide-react";
import {useWorkspace} from "../../stores/workspace";
import {useChat} from "../../stores/chat";
import {api} from "../../api";
import type {KnowledgeBase, KnowledgeDocument, KnowledgePassage, Me, SensitivityLevel} from "../../types";
import {time} from "../../shared/format";
import {usePreferences} from "../../preferences/Preferences";
import {Button, Modal, Input, Select} from "@prism/ui";
import {useKnowledgeImport, type ImportSource} from "./sources/useKnowledgeImport";
import {documentPageSize, useKnowledgeDocuments} from "./documents/useKnowledgeDocuments";
import {KnowledgeAgentAccess} from "./access/KnowledgeAgentAccess";
import {acceptedKnowledgeFiles, KnowledgeCreateSources} from "./sources/KnowledgeCreateSources";
import "./knowledge.css";
import {isTauri} from "../../desktop/runtime";
import {chooseKnowledgeDirectory} from "./local-files/localDirectory";
import type {LocalKnowledgeDirectory} from "./local-files/localDirectory";
import {KnowledgeSearchPanel} from "./search/KnowledgeSearchPanel";
import {KnowledgeOriginal} from "./documents/KnowledgeOriginal";
import {KnowledgeTextEditor} from "./documents/KnowledgeTextEditor";
import {KnowledgeFolderSync} from "./sync/KnowledgeFolderSync";
import {KnowledgeIndexHistory} from "./history/KnowledgeIndexHistory";
import {ManagedIndexPanel} from "./ManagedIndexPanel";
import {KnowledgeChunksDialog} from "./documents/KnowledgeChunksDialog";
import {KnowledgeGraphPanel} from "./knowledgeGraph/KnowledgeGraphPanel";

export interface DocumentFocus {
  base: KnowledgeBase;
  document: KnowledgeDocument;
  excerpt: string;
  source?: {seq: number; items: KnowledgePassage[]};
  sourceUnavailable?: boolean;
}

export function KnowledgePanel({
  me,
  onError,
  initialFocus,
}: {
  me: Me | null;
  onError: (err: unknown) => void;
  initialFocus: DocumentFocus | null;
}) {
  const {t, language} = usePreferences();
  const navigate = useNavigate();
  const activeAgentId = useWorkspace((state) => state.activeAgentId);
  const chatBusy = useChat((state) => state.busy);
  const [chatAgentId, setChatAgentId] = useState("");
  const [bases, setBases] = useState<KnowledgeBase[]>([]);
  const [selectedId, setSelectedId] = useState(initialFocus?.base.id ?? "");
  const [drawerMode, setDrawerMode] = useState<"documents" | "graph">("documents");
  const {
    documents,
    setDocuments,
    folders,
    setFolders,
    folder,
    setFolder,
    documentOffset,
    setDocumentOffset,
    documentTotal,
    failedOnly,
    setFailedOnly,
    reloadDocuments,
  } = useKnowledgeDocuments(selectedId, onError);
  const [createOpen, setCreateOpen] = useState(false);
  const [editingBase, setEditingBase] = useState<KnowledgeBase | null>(null);
  const [deletingBase, setDeletingBase] = useState<KnowledgeBase | null>(null);
  const [focused, setFocused] = useState(initialFocus);
  const [chunkDocument, setChunkDocument] = useState<KnowledgeDocument | null>(null);
  const [textDocument, setTextDocument] = useState<KnowledgeDocument | null>(null);
  const [syncTarget, setSyncTarget] = useState<{baseId: string; parent: string} | null>(null);
  const [renameDraft, setRenameDraft] = useState<{document: KnowledgeDocument; name: string} | null>(null);
  const [folderDraft, setFolderDraft] = useState<
    | {kind: "create"; baseId: string; parent: string; path: string}
    | {kind: "move"; document: KnowledgeDocument; targetBaseId: string; path: string}
    | {kind: "moveFolder"; baseId: string; sourcePath: string; targetBaseId: string; path: string}
    | null
  >(null);
  const [baseName, setBaseName] = useState("");
  const [baseDescription, setBaseDescription] = useState("");
  const [allowedAgentIds, setAllowedAgentIds] = useState<string[]>([]);
  const [restrictAgents, setRestrictAgents] = useState(false);
  const [baseSensitivity, setBaseSensitivity] = useState<SensitivityLevel>("L1");
  const [localDirectory, setLocalDirectory] = useState<LocalKnowledgeDirectory | null>(null);
  const [createFiles, setCreateFiles] = useState<File[]>([]);
  const [createTextOpen, setCreateTextOpen] = useState(false);
  const [createTextName, setCreateTextName] = useState("");
  const [createText, setCreateText] = useState("");
  const agents = useWorkspace((state) => state.agents);
  const agentOptions = [
    ...agents.map(({id, name}) => ({id, name})),
    ...allowedAgentIds.filter((id) => !agents.some((agent) => agent.id === id)).map((id) => ({id, name: id})),
  ];
  const [documentName, setDocumentName] = useState("");
  const [documentContent, setDocumentContent] = useState("");
  const [metadataDraft, setMetadataDraft] = useState<{
    document: KnowledgeDocument;
    category: string;
    source: string;
    sensitivity: SensitivityLevel;
  } | null>(null);
  const searchSection = useRef<HTMLElement>(null);
  const [busy, setBusy] = useState(false);
  const [reindexNotice, setReindexNotice] = useState<{
    baseId: string;
    documentName: string;
    source: "original_file" | "existing_text" | "submitted_text";
  } | null>(null);
  const [loading, setLoading] = useState(true);
  const basesError = useRef(false);

  // 知识库的写权限与 Agent 同一档（后端用 write:agents 校验）
  const canWrite = me?.permissions.includes("write:agents") ?? false;
  const shownBases =
    focused && !bases.some((base) => base.id === focused.base.id) ? [focused.base, ...bases] : bases;
  const selected = shownBases.find((item) => item.id === selectedId) ?? null;
  const textIncomplete = Boolean(createTextName.trim()) !== Boolean(createText.trim());
  const importTotal =
    createFiles.length + (localDirectory?.files.length ?? 0) + (createText.trim() && !textIncomplete ? 1 : 0);
  const chatAgents = agents.filter(
    (agent) => !selected?.allowed_agent_ids?.length || selected.allowed_agent_ids.includes(agent.id),
  );
  const chatAgent =
    chatAgents.find((agent) => agent.id === chatAgentId) ??
    chatAgents.find((agent) => agent.id === activeAgentId) ??
    chatAgents[0];
  const focusedHere = focused?.base.id === selectedId ? focused : null;
  const currentDocuments = documents.filter((item) => item.knowledge_base_id === selectedId);
  const allDocuments =
    focusedHere &&
    (folder === null || folder === (focusedHere.document.folder_path ?? "")) &&
    !currentDocuments.some((item) => item.id === focusedHere.document.id)
      ? [focusedHere.document, ...currentDocuments]
      : currentDocuments;
  const shownDocuments = failedOnly
    ? allDocuments.filter((item) => item.index_status === "failed" || item.update_status === "failed")
    : allDocuments;
  const folderParts = folder ? folder.split("/") : [];

  const reloadBases = useCallback(async () => {
    try {
      setBases((await api.knowledgeBases()).items);
      basesError.current = false;
    } catch (err) {
      if (!basesError.current) {
        basesError.current = true;
        onError(err);
      }
    } finally {
      setLoading(false);
    }
  }, [onError]);

  useEffect(() => {
    void reloadBases();
  }, [reloadBases]);
  useEffect(() => {
    if (!initialFocus) return;
    setFocused(initialFocus);
    setFailedOnly(false);
    setFolder(null);
    setDocumentOffset(0);
    setDrawerMode("documents");
    setSelectedId(initialFocus.base.id);
  }, [initialFocus, setDocumentOffset, setFailedOnly, setFolder]);
  // biome-ignore lint/correctness/useExhaustiveDependencies: Reset edit drafts when the selected base changes.
  useEffect(() => {
    setMetadataDraft(null);
    setRenameDraft(null);
    setFolderDraft(null);
    setTextDocument(null);
    setSyncTarget(null);
  }, [selectedId]);
  const {importSummary, dismissImportSummary, submitSources} = useKnowledgeImport(
    reloadDocuments,
    reloadBases,
  );
  const summary = importSummary?.baseId === selectedId ? importSummary : null;

  function openBaseForm(base: KnowledgeBase | null) {
    setEditingBase(base);
    setBaseName(base?.name ?? "");
    setBaseDescription(base?.description ?? "");
    const ids = base?.allowed_agent_ids ?? [];
    setAllowedAgentIds(ids);
    setRestrictAgents(ids.length > 0);
    setBaseSensitivity(base?.sensitivity ?? "L1");
    setLocalDirectory(null);
    setCreateFiles([]);
    setCreateTextOpen(false);
    setCreateTextName("");
    setCreateText("");
    setCreateOpen(true);
  }

  async function selectLocalDirectory() {
    if (busy) return;
    try {
      const selected = await chooseKnowledgeDirectory();
      if (selected) setLocalDirectory(selected);
    } catch (err) {
      onError(err);
    }
  }

  function openDocuments(base: KnowledgeBase, failed = false) {
    setFailedOnly(failed);
    setFolder(null);
    setDocumentOffset(0);
    setDrawerMode("documents");
    setSelectedId(base.id);
  }

  function openGraph(base: KnowledgeBase) {
    setFailedOnly(false);
    setFolder(null);
    setDocumentOffset(0);
    setDrawerMode("graph");
    setSelectedId(base.id);
  }

  function browseFolder(path: string | null) {
    if (folder === path && !documentOffset) return;
    setFocused(null);
    setFolder(path);
    setDocumentOffset(0);
    setDocuments([]);
    setFolders([]);
  }

  async function chatWithBase(baseId: string, agentId: string) {
    if (busy || useChat.getState().busy) return;
    setBusy(true);
    try {
      const conversation = await api.createConversation(agentId, undefined, {knowledge_base_ids: [baseId]});
      useWorkspace.getState().setActive(agentId);
      useChat.getState().setInput("");
      void useChat.getState().load(agentId, conversation);
      navigate("/chat");
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  async function importDirectory(baseId: string) {
    const chosen = await chooseKnowledgeDirectory();
    if (!chosen) return;
    await submitSources(
      baseId,
      chosen.files.map((item) => ({
        kind: "directory",
        name: item.relativePath,
        root: chosen.path,
        relativePath: item.relativePath,
        parentFolder: folder ?? "",
      })),
    );
  }

  async function saveBase() {
    if (
      !canWrite ||
      busy ||
      !baseName.trim() ||
      (restrictAgents && !allowedAgentIds.length) ||
      (!editingBase && textIncomplete)
    )
      return;
    setBusy(true);
    try {
      const data = {
        name: baseName.trim(),
        description: baseDescription.trim(),
        allowed_agent_ids: restrictAgents ? allowedAgentIds : [],
        sensitivity: baseSensitivity,
      };
      const saved = editingBase
        ? await api.updateKnowledgeBase(editingBase.id, data)
        : await api.createKnowledgeBase(data);
      setBases((items) =>
        editingBase ? items.map((item) => (item.id === saved.id ? saved : item)) : [saved, ...items],
      );
      setFocused((current) => (current?.base.id === saved.id ? {...current, base: saved} : current));
      setCreateOpen(false);
      if (!editingBase) {
        setFailedOnly(false);
        openDocuments(saved);
        const sources: ImportSource[] = createFiles.map((file) => ({kind: "file", name: file.name, file}));
        if (localDirectory) {
          for (const item of localDirectory.files)
            sources.push({
              kind: "directory",
              name: item.relativePath,
              root: localDirectory.path,
              relativePath: item.relativePath,
            });
        }
        if (createText.trim()) sources.push({kind: "text", name: createTextName.trim(), content: createText});
        if (sources.length) await submitSources(saved.id, sources);
      }
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  async function removeBase(base: KnowledgeBase) {
    if (!canWrite || busy) return;
    setBusy(true);
    try {
      await api.deleteKnowledgeBase(base.id);
      setDeletingBase(null);
      setBases((items) => items.filter((item) => item.id !== base.id));
      if (focused?.base.id === base.id) setFocused(null);
      if (selectedId === base.id) {
        setSelectedId("");
      }
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  async function uploadFile(file: File) {
    if (!selectedId) return;
    setBusy(true);
    try {
      await api.uploadKnowledgeDocument(selectedId, file, folder ?? undefined);
      await reloadDocuments(selectedId);
      await reloadBases();
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  async function addDocument() {
    if (!selectedId || !documentName.trim() || !documentContent.trim()) return;
    setBusy(true);
    try {
      await api.addKnowledgeDocument(selectedId, {
        name: documentName.trim(),
        content: documentContent,
        folder_path: folder ?? undefined,
      });
      setDocumentName("");
      setDocumentContent("");
      await reloadDocuments(selectedId);
      await reloadBases();
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  async function removeDocument(document: KnowledgeDocument) {
    setBusy(true);
    try {
      await api.deleteKnowledgeDocument(selectedId, document.id);
      if (focused?.document.id === document.id) setFocused(null);
      await reloadDocuments(selectedId);
      await reloadBases();
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  /** 重新排队索引：失败的任务会用同一份原件重试。 */
  async function reindexDocument(document: KnowledgeDocument) {
    if (!selectedId || busy) return;
    setBusy(true);
    try {
      const job = await api.reindexKnowledgeDocument(selectedId, document.id);
      if (job.input_source) {
        setReindexNotice({baseId: selectedId, documentName: document.name, source: job.input_source});
      }
      await reloadDocuments(selectedId);
      await reloadBases();
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  async function replaceDocument(document: KnowledgeDocument, file: File) {
    if (!selectedId || busy) return;
    setBusy(true);
    try {
      await api.replaceKnowledgeDocument(selectedId, document.id, file);
      await reloadDocuments(selectedId);
      await reloadBases();
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  async function reindexBase(baseId: string) {
    setBusy(true);
    try {
      await api.reindexKnowledgeBase(baseId);
      await reloadBases();
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  async function saveDocumentMetadata() {
    if (!metadataDraft || busy) return;
    const {document, category, source, sensitivity: level} = metadataDraft;
    setBusy(true);
    try {
      await api.updateKnowledgeDocumentMetadata(document.knowledge_base_id, document.id, {
        category,
        source,
        sensitivity: level,
      });
      setMetadataDraft(null);
      await reloadDocuments(document.knowledge_base_id);
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  async function renameDocument() {
    if (!renameDraft?.name.trim() || busy) return;
    setBusy(true);
    const {document, name} = renameDraft;
    try {
      const updated = await api.renameKnowledgeDocument(document.knowledge_base_id, document.id, name.trim());
      setFocused((current) =>
        current?.document.id === updated.id ? {...current, document: updated} : current,
      );
      setRenameDraft(null);
      await reloadDocuments(document.knowledge_base_id);
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  async function saveFolderDraft() {
    if (!folderDraft || busy) return;
    const path = folderDraft.path.trim();
    if (folderDraft.kind === "create" && !path) return;
    setBusy(true);
    try {
      if (folderDraft.kind === "create") {
        const {baseId, parent} = folderDraft;
        await api.createKnowledgeFolder(baseId, parent ? `${parent}/${path}` : path);
        await reloadDocuments(baseId);
      } else if (folderDraft.kind === "move") {
        const {document, targetBaseId} = folderDraft;
        const updated = await api.moveKnowledgeDocumentToBase(
          document.knowledge_base_id,
          document.id,
          targetBaseId,
          path,
        );
        if (targetBaseId === document.knowledge_base_id) {
          setFocused((current) =>
            current?.document.id === updated.id ? {...current, document: updated} : current,
          );
        } else {
          setFocused(null);
        }
        await reloadDocuments(document.knowledge_base_id);
        if (targetBaseId !== document.knowledge_base_id) await reloadDocuments(targetBaseId);
        await reloadBases();
      } else {
        const {baseId, sourcePath, targetBaseId} = folderDraft;
        await api.moveKnowledgeFolderToBase(baseId, sourcePath, targetBaseId, path);
        if (folder === sourcePath || folder?.startsWith(`${sourcePath}/`)) setFolder(null);
        await reloadDocuments(baseId);
        if (targetBaseId !== baseId) await reloadDocuments(targetBaseId);
        await reloadBases();
      }
      setFolderDraft(null);
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  const uploadProps: UploadProps = {
    accept: acceptedKnowledgeFiles,
    multiple: false,
    showUploadList: false,
    disabled: !canWrite || busy || !selectedId,
    beforeUpload: (file) => {
      void uploadFile(file as File);
      return false;
    },
  };

  // 有文档还在排队时轮询刷新——后台索引完成前，状态列得自己更新。
  const hasPending =
    shownBases.some(
      (item) => (item.document_counts?.pending ?? 0) > 0 || (item.document_counts?.updating ?? 0) > 0,
    ) || allDocuments.some((item) => item.index_status === "pending" || item.update_status === "pending");
  usePolling(
    async () => {
      await reloadBases();
      if (selectedId) await reloadDocuments(selectedId);
    },
    2000,
    hasPending,
  );

  const columns: TableColumnsType<KnowledgeDocument> = [
    {
      title: t("名称"),
      dataIndex: "name",
      key: "name",
      render: (value: string, item) => (
        <div className="skill-cell knowledge-document-name">
          <Text ellipsis title={value}>
            {value}
          </Text>
          {folder === null && item.folder_path && <Text type="secondary">{item.folder_path}</Text>}
          {item.category && (
            <Text type="secondary">
              {t("分类")} · {item.category}
            </Text>
          )}
          {item.source && (
            <Text type="secondary">
              {t("来源")} · {item.source}
            </Text>
          )}
          {item.sensitivity && item.sensitivity !== "L1" && (
            <Tag color={item.sensitivity === "L4" ? "error" : "warning"}>{item.sensitivity}</Tag>
          )}
          {focusedHere?.document.id === item.id && (
            <Text type="secondary">
              {t("搜索命中")} · {focusedHere.excerpt}
            </Text>
          )}
          {item.index_status === "failed" && item.index_error && (
            <Text type="danger" style={{fontSize: 12}}>
              {item.index_error}
            </Text>
          )}
          {item.update_status === "failed" && item.update_error && (
            <Text type="danger" style={{fontSize: 12}}>
              {item.update_error}
            </Text>
          )}
        </div>
      ),
    },
    {
      title: t("状态"),
      key: "index_status",
      width: 96,
      render: (_, item) => {
        const status = item.index_status ?? "ready";
        if (status === "pending") return <Tag color="processing">{t("索引中")}</Tag>;
        if (status === "failed") return <Tag color="error">{t("索引失败")}</Tag>;
        if (item.update_status === "pending") return <Tag color="processing">{t("更新中，旧版可检索")}</Tag>;
        if (item.update_status === "failed") return <Tag color="error">{t("更新失败，旧版可检索")}</Tag>;
        return <Tag color="success">{t("可检索")}</Tag>;
      },
    },
    {title: t("块数"), dataIndex: "chunk_count", key: "chunk_count", width: 80},
    {
      title: t("时间"),
      dataIndex: "created_at",
      key: "created_at",
      width: 184,
      render: (value: string) => (
        <time className="knowledge-document-time" dateTime={value}>
          {time(value, language)}
        </time>
      ),
    },
    {
      title: "",
      key: "actions",
      width: 280,
      align: "right",
      render: (_, item) => (
        <div className="knowledge-document-actions">
          {canWrite && item.editable_text && item.index_status === "ready" && (
            <Button
              type="text"
              size="small"
              title={t("编辑正文")}
              aria-label={t("编辑正文")}
              disabled={busy || item.update_status === "pending"}
              icon={<FilePenLine size={15} aria-hidden="true" />}
              onClick={() => setTextDocument(item)}
            />
          )}
          {item.chunk_count > 0 && (
            <Button
              type="text"
              size="small"
              title={t("查看分块")}
              aria-label={t("查看分块")}
              disabled={busy}
              icon={<ListTree size={15} aria-hidden="true" />}
              onClick={() => setChunkDocument(item)}
            />
          )}
          {canWrite && (
            <Button
              type="text"
              size="small"
              title={t("编辑元数据")}
              aria-label={t("编辑元数据")}
              disabled={busy}
              icon={<Tags size={15} aria-hidden="true" />}
              onClick={() =>
                setMetadataDraft({
                  document: item,
                  category: item.category ?? "",
                  source: item.source ?? "",
                  sensitivity: item.sensitivity ?? "L1",
                })
              }
            />
          )}
          {canWrite && (
            <Button
              type="text"
              size="small"
              title={t("重命名")}
              aria-label={t("重命名")}
              disabled={busy}
              icon={<Pencil size={15} aria-hidden="true" />}
              onClick={() => setRenameDraft({document: item, name: item.name})}
            />
          )}
          {canWrite && (
            <Button
              type="text"
              size="small"
              title={t("移动到目录")}
              aria-label={t("移动到目录")}
              disabled={busy}
              icon={<FolderInput size={15} aria-hidden="true" />}
              onClick={() =>
                setFolderDraft({
                  kind: "move",
                  document: item,
                  targetBaseId: item.knowledge_base_id,
                  path: item.folder_path ?? "",
                })
              }
            />
          )}
          {(item.index_status === "failed" || item.update_status === "failed") && (
            <Button
              type="text"
              size="small"
              title={t("重试")}
              aria-label={t("重试")}
              disabled={!canWrite || busy}
              icon={<RotateCcw size={15} aria-hidden="true" />}
              onClick={() => void reindexDocument(item)}
            />
          )}
          {canWrite && item.index_status === "ready" && item.update_status !== "pending" && (
            <>
              <Upload
                {...uploadProps}
                beforeUpload={(file) => {
                  void replaceDocument(item, file);
                  return false;
                }}
              >
                <Button
                  type="text"
                  size="small"
                  title={t("替换文档")}
                  aria-label={t("替换文档")}
                  disabled={busy}
                  icon={<UploadIcon size={15} aria-hidden="true" />}
                />
              </Upload>
              {!item.update_status && (
                <Button
                  type="text"
                  size="small"
                  title={t("重建索引")}
                  aria-label={t("重建索引")}
                  disabled={busy}
                  icon={<RefreshCw size={15} aria-hidden="true" />}
                  onClick={() => void reindexDocument(item)}
                />
              )}
            </>
          )}
          <Button
            type="text"
            danger
            size="small"
            title={t("删除")}
            aria-label={t("删除")}
            disabled={!canWrite || busy || item.update_status === "pending"}
            icon={<Trash2 size={15} aria-hidden="true" />}
            onClick={() => void removeDocument(item)}
          />
        </div>
      ),
    },
  ];

  return (
    <div className="workspace-page knowledge-page">
      <section className="knowledge-list-panel">
        {canWrite && (
          <div className="knowledge-list-toolbar">
            <Button variant="primary" disabled={busy} onClick={() => openBaseForm(null)}>
              <Plus className="workspace-tab-icon" aria-hidden="true" />
              {t("新建知识库")}
            </Button>
          </div>
        )}
        <div className="knowledge-grid" aria-busy={loading}>
          {shownBases.map((base) => {
            const counts = base.document_counts;
            const empty = counts?.total === 0;
            const failures = (counts?.failed ?? 0) + (counts?.update_failed ?? 0);
            return (
              <article className="knowledge-card" key={base.id}>
                <div className="knowledge-card-head">
                  <Button type="button" className="knowledge-card-title" onClick={() => openDocuments(base)}>
                    <span className="knowledge-card-icon">
                      <Database size={18} aria-hidden="true" />
                    </span>
                    <strong>{base.name}</strong>
                  </Button>
                  {base.sensitivity && base.sensitivity !== "L1" && (
                    <Tag color={base.sensitivity === "L4" ? "error" : "warning"}>{base.sensitivity}</Tag>
                  )}
                </div>
                {base.description && <p className="knowledge-card-desc">{base.description}</p>}
                {empty ? (
                  <p>{t("暂无资料")}</p>
                ) : (
                  counts && (
                    <dl>
                      <div>
                        <dt>{t("文档")}</dt>
                        <dd>{counts.total}</dd>
                      </div>
                      <div>
                        <dt>{t("可检索")}</dt>
                        <dd>{counts.ready}</dd>
                      </div>
                      {counts.pending > 0 && (
                        <div>
                          <dt>{t("索引中")}</dt>
                          <dd>{counts.pending}</dd>
                        </div>
                      )}
                      {!!counts.updating && (
                        <div>
                          <dt>{t("更新中")}</dt>
                          <dd>{counts.updating}</dd>
                        </div>
                      )}
                      {failures > 0 && (
                        <div>
                          <dt>{t("索引失败")}</dt>
                          <dd>
                            <UnstyledButton
                              type="button"
                              className="knowledge-count-link"
                              onClick={() => openDocuments(base, true)}
                            >
                              {failures}
                            </UnstyledButton>
                          </dd>
                        </div>
                      )}
                    </dl>
                  )
                )}
                <div className="knowledge-card-actions">
                  <Button
                    type="text"
                    size="small"
                    className="knowledge-open-documents"
                    icon={<Files size={15} aria-hidden="true" />}
                    onClick={() => openDocuments(base)}
                  >
                    {t(canWrite ? (empty ? "添加资料" : "管理文档") : "查看文档")}
                  </Button>
                  <Button
                    type="text"
                    size="small"
                    className="knowledge-open-graph"
                    icon={<Network size={15} aria-hidden="true" />}
                    onClick={() => openGraph(base)}
                  >
                    {t("知识图谱")}
                  </Button>
                  {canWrite && (
                    <>
                      <Button
                        type="text"
                        size="small"
                        disabled={busy}
                        aria-label={t("编辑")}
                        title={t("编辑")}
                        icon={<Pencil size={15} aria-hidden="true" />}
                        onClick={() => openBaseForm(base)}
                      />
                      <Button
                        type="text"
                        size="small"
                        danger
                        disabled={busy}
                        aria-label={t("删除")}
                        title={t("删除")}
                        icon={<Trash2 size={15} aria-hidden="true" />}
                        onClick={() => setDeletingBase(base)}
                      />
                    </>
                  )}
                </div>
              </article>
            );
          })}
        </div>
        {!shownBases.length && (
          <div className="knowledge-empty" role="status">
            {t(loading ? "加载中…" : "还没有知识库。")}
          </div>
        )}
      </section>
      <Drawer
        placement="right"
        width="min(920px, 100vw)"
        className="knowledge-documents-drawer"
        backdropClassName="knowledge-drawer-backdrop"
        open={Boolean(selected)}
        title={
          selected && (
            <span className="knowledge-drawer-title">
              <span className="knowledge-card-icon">
                <Database size={17} aria-hidden="true" />
              </span>
              {selected.name}
            </span>
          )
        }
        onClose={() => setSelectedId("")}
      >
        {selected && (
          <div className="knowledge-drawer-content" key={selected.id}>
            {drawerMode === "documents" && (
              <>
                {(focusedHere?.source || focusedHere?.sourceUnavailable) && (
                  <section className="knowledge-drawer-section">
                    <h2>{focusedHere.document.name}</h2>
                    {focusedHere.sourceUnavailable && (
                      <p role="status">{t("引用片段已不可用，可能已被重新索引。")}</p>
                    )}
                    {focusedHere.source?.items.map((item) => (
                      <div key={item.seq}>
                        <Text strong>
                          {t("片段 {0}", item.seq)}
                          {item.page_number && ` · ${t("第 {0} 页", item.page_number)}`}
                          {item.seq === focusedHere.source?.seq && t("· 引用")}
                        </Text>
                        <pre className="payload">{item.text}</pre>
                      </div>
                    ))}
                    <KnowledgeOriginal
                      key={focusedHere.document.id}
                      baseId={selected.id}
                      id={focusedHere.document.id}
                      name={focusedHere.document.name}
                      pageNumber={
                        focusedHere.source?.items.find((item) => item.seq === focusedHere.source?.seq)
                          ?.page_number
                      }
                    />
                  </section>
                )}
                <section className="knowledge-drawer-section">
                  <div className="knowledge-drawer-toolbar">
                    <h2>{t("文档")}</h2>
                    {canWrite && (
                      <Upload {...uploadProps}>
                        <Button
                          type="primary"
                          size="small"
                          icon={<UploadIcon size={15} aria-hidden="true" />}
                          loading={busy}
                          title={t("上传文件")}
                          aria-label={t("上传文件")}
                        >
                          {t("上传文件")}
                        </Button>
                      </Upload>
                    )}
                  </div>
                  <div className="knowledge-drawer-actions knowledge-document-tools">
                    {canWrite && selected.chunk_count > 0 && (
                      <Button
                        size="small"
                        type="text"
                        icon={<DatabaseZap size={15} aria-hidden="true" />}
                        disabled={busy}
                        onClick={() => void reindexBase(selected.id)}
                      >
                        {t("重建整库向量")}
                      </Button>
                    )}
                    {!!selected.document_counts?.ready && (
                      <Button
                        size="small"
                        type="text"
                        icon={<Search size={15} aria-hidden="true" />}
                        onClick={() => searchSection.current?.scrollIntoView({block: "start"})}
                      >
                        {t("检索测试")}
                      </Button>
                    )}
                    {canWrite && !failedOnly && (
                      <Button
                        size="small"
                        type="text"
                        icon={<FolderPlus size={15} aria-hidden="true" />}
                        disabled={busy}
                        onClick={() =>
                          setFolderDraft({
                            kind: "create",
                            baseId: selected.id,
                            parent: folder ?? "",
                            path: "",
                          })
                        }
                      >
                        {t("新建文件夹")}
                      </Button>
                    )}
                    {canWrite && isTauri() && (
                      <Button
                        size="small"
                        type="text"
                        icon={<FolderOpen size={15} aria-hidden="true" />}
                        disabled={busy}
                        onClick={() => {
                          setBusy(true);
                          void importDirectory(selected.id)
                            .catch(onError)
                            .finally(() => setBusy(false));
                        }}
                      >
                        {t("导入文件夹")}
                      </Button>
                    )}
                    {canWrite && isTauri() && !failedOnly && (
                      <Button
                        size="small"
                        disabled={busy}
                        type="text"
                        icon={<RefreshCw size={15} aria-hidden="true" />}
                        onClick={() => setSyncTarget({baseId: selected.id, parent: folder ?? ""})}
                      >
                        {t("同步本地文件夹")}
                      </Button>
                    )}
                  </div>
                  <small className="muted">
                    {t("块数")} {selected.chunk_count} · {t("嵌入模型")} {selected.embedding_model}
                  </small>
                  <KnowledgeIndexHistory key={selected.id} baseId={selected.id} />
                  {reindexNotice?.baseId === selected.id && (
                    <div className="knowledge-import-summary">
                      <span role="status">
                        {t(
                          reindexNotice.source === "original_file"
                            ? "「{0}」已排队，将重新解析原件。"
                            : reindexNotice.source === "submitted_text"
                              ? "「{0}」已排队，将为提交的文本建立索引。"
                              : "「{0}」已排队，将用现有文本重建索引，不重新解析原件或运行 OCR。",
                          reindexNotice.documentName,
                        )}
                      </span>
                      <Button size="small" onClick={() => setReindexNotice(null)}>
                        {t("关闭")}
                      </Button>
                    </div>
                  )}
                  {summary && (
                    <div role="status" className="knowledge-import-summary">
                      <strong>
                        {t("已提交 {0} 项，提交失败 {1} 项", summary.submitted, summary.failed.length)}
                      </strong>
                      {summary.remaining > 0 && (
                        <small className="muted">{t("还有 {0} 项正在提交", summary.remaining)}</small>
                      )}
                      <small className="muted">{t("文档是否可检索，请查看下方索引状态。")}</small>
                      {summary.failed.length > 0 && (
                        <>
                          <ul>
                            {summary.failed.map(({source, reason}) => (
                              <li key={`${source.name}-${reason}`}>
                                {source.name} · {reason}
                              </li>
                            ))}
                          </ul>
                          <Button
                            size="small"
                            disabled={busy}
                            onClick={() => {
                              setBusy(true);
                              void submitSources(
                                summary.baseId,
                                summary.failed.map((item) => item.source),
                                summary.submitted,
                              ).finally(() => setBusy(false));
                            }}
                          >
                            {t("重试失败项")}
                          </Button>
                        </>
                      )}
                      <Button size="small" disabled={busy} onClick={dismissImportSummary}>
                        {t("关闭导入结果")}
                      </Button>
                    </div>
                  )}
                  {canWrite && !!selected.document_counts?.ready && chatAgent && (
                    <div className="knowledge-drawer-chat">
                      <label>
                        <span>{t("Agent")}</span>
                        <Select
                          size="small"
                          value={chatAgent.id}
                          label={t("Agent")}
                          onChange={setChatAgentId}
                          options={chatAgents.map((agent) => ({value: agent.id, label: agent.name}))}
                        />
                      </label>
                      <Button
                        size="small"
                        disabled={busy || chatBusy}
                        onClick={() => void chatWithBase(selected.id, chatAgent.id)}
                      >
                        {t("用此库对话")}
                      </Button>
                    </div>
                  )}
                  {failedOnly && (
                    <Button size="small" onClick={() => setFailedOnly(false)}>
                      {t("查看全部文档")}
                    </Button>
                  )}
                  {canWrite && (
                    <Collapsible className="knowledge-import">
                      <CollapsibleTrigger>{t("粘贴文本导入")}</CollapsibleTrigger>
                      <CollapsibleContent className="stack">
                        <Input
                          value={documentName}
                          onChange={(event) => setDocumentName(event.target.value)}
                          placeholder={t("文档名称")}
                        />
                        <Input.TextArea
                          rows={4}
                          value={documentContent}
                          onChange={(event) => setDocumentContent(event.target.value)}
                          placeholder={t("粘贴纯文本内容，服务端自动切块并向量化")}
                        />
                        <Button
                          type="primary"
                          className="knowledge-import-submit"
                          disabled={busy || !documentName.trim() || !documentContent.trim()}
                          onClick={() => void addDocument()}
                        >
                          {t("导入文档")}
                        </Button>
                      </CollapsibleContent>
                    </Collapsible>
                  )}
                  {!failedOnly && (folders.length > 0 || folder !== null) && (
                    <div className="knowledge-folder-browser">
                      <nav aria-label={t("知识库目录")}>
                        <Button
                          type="text"
                          size="small"
                          icon={<Files size={15} aria-hidden="true" />}
                          aria-current={folder === null ? "page" : undefined}
                          onClick={() => browseFolder(null)}
                        >
                          {t("全部文档")}
                        </Button>
                        <Button
                          type="text"
                          size="small"
                          icon={<FolderOpen size={15} aria-hidden="true" />}
                          aria-current={folder === "" ? "page" : undefined}
                          onClick={() => browseFolder("")}
                        >
                          {t("根目录")}
                        </Button>
                        {folderParts.map((part, index) => {
                          const path = folderParts.slice(0, index + 1).join("/");
                          return (
                            <Button
                              key={path}
                              type="text"
                              size="small"
                              aria-current={folder === path ? "page" : undefined}
                              onClick={() => browseFolder(path)}
                            >
                              {part}
                            </Button>
                          );
                        })}
                      </nav>
                      {!!folders.length && (
                        <div className="knowledge-folder-children">
                          {folders.map((child) => (
                            <div key={child.path} className="knowledge-folder-row">
                              <Button
                                size="small"
                                type="text"
                                disabled={busy}
                                icon={<FolderOpen size={15} aria-hidden="true" />}
                                onClick={() => browseFolder(child.path)}
                              >
                                {child.name}
                              </Button>
                              {canWrite && (
                                <Button
                                  type="text"
                                  size="small"
                                  title={t("移动文件夹")}
                                  aria-label={t("移动文件夹")}
                                  disabled={busy}
                                  icon={<FolderInput size={15} aria-hidden="true" />}
                                  onClick={() =>
                                    setFolderDraft({
                                      kind: "moveFolder",
                                      baseId: selected.id,
                                      sourcePath: child.path,
                                      targetBaseId: selected.id,
                                      path: "",
                                    })
                                  }
                                />
                              )}
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                  )}
                  {!loading && !shownDocuments.length ? (
                    <Empty
                      className="knowledge-documents-empty"
                      image={folder !== null ? <FolderOpen size={26} /> : <Files size={26} />}
                      description={t(folder !== null ? "该目录没有直接包含的文档。" : "该知识库还没有文档。")}
                    >
                      {folder !== null && !failedOnly && (
                        <Button type="link" size="small" onClick={() => browseFolder(null)}>
                          {t("查看全部文档")}
                        </Button>
                      )}
                    </Empty>
                  ) : (
                    <Table<KnowledgeDocument>
                      className="knowledge-document-table"
                      rowKey="id"
                      size="small"
                      columns={columns}
                      dataSource={shownDocuments}
                      loading={loading}
                      pagination={false}
                      scroll={{x: 820}}
                      rowClassName={(item) => (focusedHere?.document.id === item.id ? "search-match" : "")}
                    />
                  )}
                  {(documentOffset > 0 || documentTotal > documentPageSize) && (
                    <Pagination
                      className="knowledge-document-pagination"
                      current={Math.floor(documentOffset / documentPageSize) + 1}
                      pageSize={documentPageSize}
                      pageSizeOptions={[documentPageSize]}
                      total={documentTotal}
                      onChange={(page) => {
                        if (!busy) setDocumentOffset((page - 1) * documentPageSize);
                      }}
                    />
                  )}
                  {canWrite && (
                    <small className="muted knowledge-file-hint">
                      {t(
                        "支持 .txt / .md / .csv / .log / .html / .pdf / .docx / .xlsx / .ppt / .pptx / 图片，单文件上限 5 MB",
                      )}
                    </small>
                  )}
                </section>
                {canWrite && (
                  <ManagedIndexPanel key={`index-${selected.id}`} baseId={selected.id} onError={onError} />
                )}
                <KnowledgeSearchPanel
                  key={selected.id}
                  baseId={selected.id}
                  sectionRef={searchSection}
                  onError={onError}
                />
              </>
            )}
            {drawerMode === "graph" && (
              <KnowledgeGraphPanel key={`graph-${selected.id}`} baseId={selected.id} onError={onError} />
            )}
          </div>
        )}
      </Drawer>
      {syncTarget && (
        <KnowledgeFolderSync
          baseId={syncTarget.baseId}
          parent={syncTarget.parent}
          onClose={() => setSyncTarget(null)}
          onSynced={() => {
            void reloadDocuments(syncTarget.baseId);
            void reloadBases();
          }}
        />
      )}
      {textDocument && (
        <KnowledgeTextEditor
          key={textDocument.id}
          document={textDocument}
          onClose={() => setTextDocument(null)}
          onQueued={() => {
            setTextDocument(null);
            void reloadDocuments(textDocument.knowledge_base_id);
            void reloadBases();
          }}
        />
      )}
      <Modal
        footer={null}
        open={folderDraft !== null}
        title={t(
          folderDraft?.kind === "create"
            ? "新建文件夹"
            : folderDraft?.kind === "moveFolder"
              ? "移动文件夹"
              : "移动到目录",
        )}
        closeLabel={t("关闭")}
        closeDisabled={busy}
        onOpenChange={(open) => {
          if (!open && !busy) setFolderDraft(null);
        }}
      >
        {folderDraft && (
          <form
            className="ui-dialog-form"
            onSubmit={(event) => {
              event.preventDefault();
              void saveFolderDraft();
            }}
          >
            {folderDraft.kind === "create" ? (
              <small className="muted">
                {t("所在目录")} · {folderDraft.parent || t("根目录")}
              </small>
            ) : folderDraft.kind === "move" ? (
              <small className="muted">{folderDraft.document.name}</small>
            ) : (
              <small className="muted">
                {t("文件夹")} · {folderDraft.sourcePath}
              </small>
            )}
            {folderDraft.kind !== "create" && (
              <label>
                {t("目标知识库")}
                <Select
                  size="small"
                  value={folderDraft.targetBaseId}
                  label={t("目标知识库")}
                  disabled={busy}
                  onChange={(value) => setFolderDraft({...folderDraft, targetBaseId: value})}
                  options={shownBases.map((base) => ({value: base.id, label: base.name}))}
                />
              </label>
            )}
            <label>
              {t(
                folderDraft.kind === "create"
                  ? "文件夹名称"
                  : folderDraft.kind === "move"
                    ? "目标目录"
                    : "目标父目录",
              )}
              <Input
                value={folderDraft.path}
                maxLength={1024}
                disabled={busy}
                placeholder={folderDraft.kind === "create" ? undefined : t("留空表示目标知识库根目录")}
                onChange={(event) => setFolderDraft({...folderDraft, path: event.target.value})}
              />
            </label>
            {folderDraft.kind !== "create" && (
              <small className="muted">{t("使用 / 分隔层级，目标目录不存在时会创建。")}</small>
            )}
            <Button
              type="submit"
              variant="primary"
              disabled={
                busy ||
                (folderDraft.kind === "create" && !folderDraft.path.trim()) ||
                (folderDraft.kind === "move" &&
                  folderDraft.targetBaseId === folderDraft.document.knowledge_base_id &&
                  folderDraft.path.trim() === (folderDraft.document.folder_path ?? ""))
              }
            >
              {t("保存")}
            </Button>
          </form>
        )}
      </Modal>
      <Modal
        footer={null}
        open={renameDraft !== null}
        title={t("重命名文档")}
        closeLabel={t("关闭")}
        closeDisabled={busy}
        onOpenChange={(open) => {
          if (!open && !busy) setRenameDraft(null);
        }}
      >
        {renameDraft && (
          <form
            className="ui-dialog-form"
            onSubmit={(event) => {
              event.preventDefault();
              void renameDocument();
            }}
          >
            <label>
              {t("文档名称")}
              <Input
                required
                value={renameDraft.name}
                maxLength={200}
                disabled={busy}
                onChange={(event) => setRenameDraft({...renameDraft, name: event.target.value})}
              />
            </label>
            <Button
              type="submit"
              variant="primary"
              disabled={
                busy || !renameDraft.name.trim() || renameDraft.name.trim() === renameDraft.document.name
              }
            >
              {t("保存")}
            </Button>
          </form>
        )}
      </Modal>
      {chunkDocument && (
        <KnowledgeChunksDialog
          key={chunkDocument.id}
          document={chunkDocument}
          canWrite={
            canWrite && chunkDocument.index_status !== "pending" && chunkDocument.update_status !== "pending"
          }
          onClose={() => setChunkDocument(null)}
        />
      )}
      <Modal
        footer={null}
        open={metadataDraft !== null}
        title={t("编辑元数据")}
        closeLabel={t("关闭")}
        closeDisabled={busy}
        onOpenChange={(open) => {
          if (!open && !busy) setMetadataDraft(null);
        }}
      >
        {metadataDraft && (
          <form
            className="ui-dialog-form"
            onSubmit={(event) => {
              event.preventDefault();
              void saveDocumentMetadata();
            }}
          >
            <label>
              {t("分类")}
              <Input
                value={metadataDraft.category}
                maxLength={120}
                disabled={busy}
                onChange={(event) => setMetadataDraft({...metadataDraft, category: event.target.value})}
              />
            </label>
            <label>
              {t("来源")}
              <Input
                value={metadataDraft.source}
                maxLength={500}
                disabled={busy}
                onChange={(event) => setMetadataDraft({...metadataDraft, source: event.target.value})}
              />
            </label>
            <label>
              {t("数据级别")}
              <Select
                value={metadataDraft.sensitivity}
                disabled={busy}
                label={t("数据级别")}
                onChange={(value) =>
                  setMetadataDraft({...metadataDraft, sensitivity: value as SensitivityLevel})
                }
                options={(["L1", "L2", "L3", "L4"] as SensitivityLevel[]).map((level) => ({
                  value: level,
                  label: `${level} · ${t(
                    (
                      {
                        L1: "公开",
                        L2: "内部",
                        L3: "机密",
                        L4: "绝密",
                      } as Record<SensitivityLevel, string>
                    )[level],
                  )}`,
                }))}
              />
              <small className="muted">{t("下调级别会写一条 sensitivity.downgrade 审计。")}</small>
            </label>
            <Button type="submit" variant="primary" disabled={busy}>
              {t("保存")}
            </Button>
          </form>
        )}
      </Modal>
      {canWrite && (
        <Modal
          footer={null}
          open={createOpen}
          wide
          title={t(editingBase ? "编辑知识库" : "新建知识库")}
          closeLabel={t("关闭")}
          closeDisabled={busy}
          onOpenChange={(open) => {
            if (!busy) setCreateOpen(open);
          }}
        >
          <form
            className="ui-dialog-form"
            onSubmit={(event) => {
              event.preventDefault();
              void saveBase();
            }}
          >
            <label>
              {t("知识库名称")}
              <Input
                value={baseName}
                disabled={busy}
                onChange={(event) => setBaseName(event.target.value)}
                placeholder={t("知识库名称，例如 运维手册")}
                maxLength={120}
                required
              />
            </label>
            <label>
              {t("描述（可选）")}
              <Input
                value={baseDescription}
                disabled={busy}
                maxLength={1000}
                onChange={(event) => setBaseDescription(event.target.value)}
              />
            </label>
            <label>
              {t("数据级别")}
              <Select
                value={baseSensitivity}
                disabled={busy}
                label={t("数据级别")}
                onChange={(value) => setBaseSensitivity(value as SensitivityLevel)}
                options={(["L1", "L2", "L3", "L4"] as SensitivityLevel[]).map((level) => ({
                  value: level,
                  label: `${level} · ${t(
                    (
                      {
                        L1: "公开",
                        L2: "内部",
                        L3: "机密",
                        L4: "绝密",
                      } as Record<SensitivityLevel, string>
                    )[level],
                  )}`,
                }))}
              />
              <small className="muted">{t("其下文档默认继承这个级别；级别参与外发与授权判定。")}</small>
            </label>{" "}
            {!editingBase && (
              <KnowledgeCreateSources
                busy={busy}
                createFiles={createFiles}
                setCreateFiles={setCreateFiles}
                localDirectory={localDirectory}
                setLocalDirectory={setLocalDirectory}
                selectLocalDirectory={selectLocalDirectory}
                createTextOpen={createTextOpen}
                setCreateTextOpen={setCreateTextOpen}
                createTextName={createTextName}
                setCreateTextName={setCreateTextName}
                createText={createText}
                setCreateText={setCreateText}
                importTotal={importTotal}
                textIncomplete={textIncomplete}
              />
            )}
            <KnowledgeAgentAccess
              busy={busy}
              restrictAgents={restrictAgents}
              setRestrictAgents={setRestrictAgents}
              agentOptions={agentOptions}
              allowedAgentIds={allowedAgentIds}
              setAllowedAgentIds={setAllowedAgentIds}
            />
            <div className="ui-dialog-actions">
              <Button disabled={busy} onClick={() => setCreateOpen(false)}>
                {t("取消")}
              </Button>
              <Button
                type="submit"
                variant="primary"
                disabled={
                  busy ||
                  !baseName.trim() ||
                  (restrictAgents && !allowedAgentIds.length) ||
                  (!editingBase && textIncomplete)
                }
              >
                {t(editingBase ? "保存" : importTotal ? "创建并导入" : "创建知识库")}
              </Button>
            </div>
          </form>
        </Modal>
      )}
      {canWrite && (
        <Modal
          footer={null}
          open={deletingBase !== null}
          title={t("删除知识库")}
          closeLabel={t("关闭")}
          closeDisabled={busy}
          onOpenChange={(open) => {
            if (!open && !busy) setDeletingBase(null);
          }}
        >
          <p>{t("删除「{0}」将同时删除其中的文档，且无法撤销。", deletingBase?.name ?? "")}</p>
          <div className="ui-dialog-actions">
            <Button disabled={busy} onClick={() => setDeletingBase(null)}>
              {t("取消")}
            </Button>
            <Button
              variant="danger"
              disabled={busy || !deletingBase}
              onClick={() => {
                if (deletingBase) void removeBase(deletingBase);
              }}
            >
              {t("删除")}
            </Button>
          </div>
        </Modal>
      )}
    </div>
  );
}
