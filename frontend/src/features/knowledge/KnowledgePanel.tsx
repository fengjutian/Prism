import {
  Button as ShadButton,
  Checkbox as ShadCheckbox,
  Collapsible as ShadCollapsible,
  CollapsibleContent as ShadCollapsibleContent,
  CollapsibleTrigger as ShadCollapsibleTrigger,
  RadioGroup,
  RadioGroupItem,
} from "../../shared/ui/shadcn";
import {useCallback, useEffect, useRef, useState} from "react";
import {useNavigate} from "react-router-dom";
import {Button, Drawer, Empty, Input, List, Space, Table, Tag, Typography, Upload} from "../../shared/ui/kit";
import type {TableColumnsType, UploadProps} from "../../shared/ui/kit";
import {Upload as UploadIcon} from "lucide-react";
import {
  ClipboardPaste,
  Database,
  FilePenLine,
  Files,
  FolderInput,
  FolderOpen,
  FolderPlus,
  ListTree,
  Pencil,
  Plus,
  RefreshCw,
  Trash2,
} from "lucide-react";
import {useWorkspace} from "../../stores/workspace";
import {useChat} from "../../stores/chat";
import {api} from "../../api";
import type {
  KnowledgeBase,
  KnowledgeDocument,
  KnowledgeFolder,
  KnowledgePassage,
  KnowledgeSearchDiagnostics,
  KnowledgeSearchHit,
  Me,
  SensitivityLevel,
} from "../../types";
import {time} from "../../shared/format";
import {usePreferences} from "../../preferences/Preferences";
import {Button as UiButton, Dialog, Input as UiInput} from "../../shared/ui/controls";
import "./knowledge.css";
import {isTauri} from "../../desktop/runtime";
import {chooseKnowledgeDirectory, localKnowledgeDestination, readLocalKnowledgeFile} from "./localDirectory";
import type {LocalKnowledgeDirectory} from "./localDirectory";
import {KnowledgeOriginal} from "./KnowledgeOriginal";
import {KnowledgeChunksDialog} from "./KnowledgeChunksDialog";
import {KnowledgeTextEditor} from "./KnowledgeTextEditor";
import {KnowledgeFolderSync} from "./KnowledgeFolderSync";

const acceptedKnowledgeFiles =
  ".txt,.md,.csv,.log,.html,.htm,.pdf,.docx,.xlsx,.png,.jpg,.jpeg,.tif,.tiff,.bmp";
const documentPageSize = 50;

type ImportSource =
  | {kind: "file"; name: string; file: File}
  | {kind: "directory"; name: string; root: string; relativePath: string; parentFolder?: string}
  | {kind: "text"; name: string; content: string};
type ImportFailure = {source: ImportSource; reason: string};
type ImportSummary = {baseId: string; submitted: number; failed: ImportFailure[]; remaining: number};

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
  const [createOpen, setCreateOpen] = useState(false);
  const [editingBase, setEditingBase] = useState<KnowledgeBase | null>(null);
  const [deletingBase, setDeletingBase] = useState<KnowledgeBase | null>(null);
  const [focused, setFocused] = useState(initialFocus);
  const [chunkDocument, setChunkDocument] = useState<KnowledgeDocument | null>(null);
  const [textDocument, setTextDocument] = useState<KnowledgeDocument | null>(null);
  const [syncTarget, setSyncTarget] = useState<{baseId: string; parent: string} | null>(null);
  const [documents, setDocuments] = useState<KnowledgeDocument[]>([]);
  const [folders, setFolders] = useState<KnowledgeFolder[]>([]);
  const [folder, setFolder] = useState<string | null>(null);
  const [documentOffset, setDocumentOffset] = useState(0);
  const [documentTotal, setDocumentTotal] = useState(0);
  const [renameDraft, setRenameDraft] = useState<{document: KnowledgeDocument; name: string} | null>(null);
  const [folderDraft, setFolderDraft] = useState<
    | {kind: "create"; baseId: string; parent: string; path: string}
    | {kind: "move"; document: KnowledgeDocument; path: string}
    | null
  >(null);
  const documentRequest = useRef(0);
  const [hits, setHits] = useState<KnowledgeSearchHit[]>([]);
  const [diagnostics, setDiagnostics] = useState<KnowledgeSearchDiagnostics>();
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
  const [importSummary, setImportSummary] = useState<ImportSummary | null>(null);
  const agents = useWorkspace((state) => state.agents);
  const agentOptions = [
    ...agents.map(({id, name}) => ({id, name})),
    ...allowedAgentIds.filter((id) => !agents.some((agent) => agent.id === id)).map((id) => ({id, name: id})),
  ];
  const [documentName, setDocumentName] = useState("");
  const [documentContent, setDocumentContent] = useState("");
  const [query, setQuery] = useState("");
  const [categoryFilter, setCategoryFilter] = useState("");
  const [sourceFilter, setSourceFilter] = useState("");
  const [metadataDraft, setMetadataDraft] = useState<{
    document: KnowledgeDocument;
    category: string;
    source: string;
    sensitivity: SensitivityLevel;
  } | null>(null);
  const [searched, setSearched] = useState(false);
  const [passage, setPassage] = useState<{hit: KnowledgeSearchHit; items: KnowledgePassage[]} | null>(null);
  const [failedOnly, setFailedOnly] = useState(false);
  const documentView = useRef({folder, documentOffset, failedOnly});
  const selection = useRef(selectedId);
  const searchSection = useRef<HTMLElement>(null);
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);

  // 知识库的写权限与 Agent 同一档（后端用 write:agents 校验）
  const canWrite = me?.permissions.includes("write:agents") ?? false;
  const shownBases =
    focused && !bases.some((base) => base.id === focused.base.id) ? [focused.base, ...bases] : bases;
  const selected = shownBases.find((item) => item.id === selectedId) ?? null;
  const summary = importSummary?.baseId === selectedId ? importSummary : null;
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
    } catch (err) {
      onError(err);
    } finally {
      setLoading(false);
    }
  }, [onError]);

  const reloadDocuments = useCallback(
    async (baseId: string) => {
      const requestId = ++documentRequest.current;
      if (!baseId) {
        setDocuments([]);
        setFolders([]);
        setDocumentTotal(0);
        return;
      }
      const {folder, documentOffset, failedOnly} = documentView.current;
      try {
        const [page, children] = await Promise.all([
          api.knowledgeDocuments(baseId, failedOnly, folder ?? undefined, documentOffset),
          failedOnly ? [] : api.knowledgeFolders(baseId, folder ?? ""),
        ]);
        if (selection.current !== baseId || requestId !== documentRequest.current) return;
        if (documentOffset > 0 && !page.items.length) {
          setDocumentOffset(Math.max(0, documentOffset - documentPageSize));
          return;
        }
        setDocuments(page.items);
        setFolders(children);
        setDocumentTotal(page.total);
      } catch (err) {
        if (requestId === documentRequest.current) onError(err);
      }
    },
    [onError],
  );

  useEffect(() => {
    void reloadBases();
  }, [reloadBases]);
  useEffect(() => {
    if (!initialFocus) return;
    setFocused(initialFocus);
    setFailedOnly(false);
    setFolder(null);
    setDocumentOffset(0);
    setSelectedId(initialFocus.base.id);
  }, [initialFocus]);
  useEffect(() => {
    selection.current = selectedId;
    setQuery("");
    setHits([]);
    setDiagnostics(undefined);
    setSearched(false);
    setPassage(null);
    setCategoryFilter("");
    setSourceFilter("");
    setMetadataDraft(null);
    setRenameDraft(null);
    setFolderDraft(null);
    setTextDocument(null);
    setSyncTarget(null);
  }, [selectedId]);
  useEffect(() => {
    documentView.current = {folder, documentOffset, failedOnly};
    void reloadDocuments(selectedId);
  }, [selectedId, folder, documentOffset, failedOnly, reloadDocuments]);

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

  async function submitSources(baseId: string, sources: ImportSource[], submitted = 0) {
    const failed: ImportFailure[] = [];
    let remaining = sources.length;
    setImportSummary({baseId, submitted, failed: [], remaining});
    for (const source of sources) {
      try {
        if (source.kind === "text") {
          await api.addKnowledgeDocument(baseId, {name: source.name, content: source.content});
        } else if (source.kind === "directory") {
          const target = localKnowledgeDestination(source.relativePath, source.parentFolder);
          const file = new File(
            [await readLocalKnowledgeFile(source.root, source.relativePath)],
            target.filename,
          );
          await api.uploadKnowledgeDocument(baseId, file, target.folderPath);
        } else {
          await api.uploadKnowledgeDocument(baseId, source.file);
        }
        submitted += 1;
      } catch (err) {
        failed.push({source, reason: err instanceof Error ? err.message : String(err)});
      }
      remaining -= 1;
      setImportSummary({baseId, submitted, failed: [...failed], remaining});
    }
    await reloadDocuments(baseId);
    await reloadBases();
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
    if (!selectedId) return;
    setBusy(true);
    try {
      await api.reindexKnowledgeDocument(selectedId, document.id);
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

  async function runSearch() {
    if (!selectedId || !query.trim()) return;
    setBusy(true);
    try {
      const result = await api.searchKnowledge(selectedId, query.trim(), 4, true, {
        category: categoryFilter.trim(),
        source: sourceFilter.trim(),
      });
      if (selection.current !== selectedId) return;
      setHits(result.hits);
      setDiagnostics(result.diagnostics);
      setSearched(true);
      setPassage(null);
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
    if (!renameDraft || !renameDraft.name.trim() || busy) return;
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
      } else {
        const {document} = folderDraft;
        const updated = await api.moveKnowledgeDocument(document.knowledge_base_id, document.id, path);
        setFocused((current) =>
          current?.document.id === updated.id ? {...current, document: updated} : current,
        );
        await reloadDocuments(document.knowledge_base_id);
      }
      setFolderDraft(null);
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  async function openPassage(hit: KnowledgeSearchHit) {
    setBusy(true);
    try {
      const items = await api.knowledgePassages(selectedId, hit.document_id, hit.seq);
      if (selection.current === selectedId) setPassage({hit, items});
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
  useEffect(() => {
    if (!hasPending) return;
    const timer = setInterval(() => {
      void reloadBases();
      if (selectedId) void reloadDocuments(selectedId);
    }, 2000);
    return () => clearInterval(timer);
  }, [selectedId, hasPending, reloadDocuments, reloadBases]);

  const columns: TableColumnsType<KnowledgeDocument> = [
    {
      title: t("名称"),
      dataIndex: "name",
      key: "name",
      render: (value: string, item) => (
        <div className="skill-cell">
          <Typography.Text>{value}</Typography.Text>
          {folder === null && item.folder_path && (
            <Typography.Text type="secondary">{item.folder_path}</Typography.Text>
          )}
          {item.category && (
            <Typography.Text type="secondary">
              {t("分类")} · {item.category}
            </Typography.Text>
          )}
          {item.source && (
            <Typography.Text type="secondary">
              {t("来源")} · {item.source}
            </Typography.Text>
          )}
          {item.sensitivity && item.sensitivity !== "L1" && (
            <Tag color={item.sensitivity === "L4" ? "error" : "warning"}>{item.sensitivity}</Tag>
          )}
          {focusedHere?.document.id === item.id && (
            <Typography.Text type="secondary">
              {t("搜索命中")} · {focusedHere.excerpt}
            </Typography.Text>
          )}
          {item.index_status === "failed" && item.index_error && (
            <Typography.Text type="danger" style={{fontSize: 12}}>
              {item.index_error}
            </Typography.Text>
          )}
          {item.update_status === "failed" && item.update_error && (
            <Typography.Text type="danger" style={{fontSize: 12}}>
              {item.update_error}
            </Typography.Text>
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
      width: 170,
      render: (value: string) => <Typography.Text type="secondary">{time(value, language)}</Typography.Text>,
    },
    {
      title: "",
      key: "actions",
      width: 210,
      align: "right",
      render: (_, item) => (
        <Space size={0} wrap>
          {canWrite && item.editable_text && item.index_status === "ready" && (
            <Button
              type="text"
              size="small"
              disabled={busy || item.update_status === "pending"}
              icon={<FilePenLine size={14} aria-hidden="true" />}
              onClick={() => setTextDocument(item)}
            >
              {t("编辑正文")}
            </Button>
          )}
          {item.chunk_count > 0 && (
            <Button
              type="text"
              size="small"
              disabled={busy}
              icon={<ListTree size={14} aria-hidden="true" />}
              onClick={() => setChunkDocument(item)}
            >
              {t("查看分块")}
            </Button>
          )}
          {canWrite && (
            <Button
              type="text"
              size="small"
              disabled={busy}
              onClick={() =>
                setMetadataDraft({
                  document: item,
                  category: item.category ?? "",
                  source: item.source ?? "",
                  sensitivity: item.sensitivity ?? "L1",
                })
              }
            >
              {t("编辑元数据")}
            </Button>
          )}
          {canWrite && (
            <Button
              type="text"
              size="small"
              disabled={busy}
              icon={<Pencil size={14} aria-hidden="true" />}
              onClick={() => setRenameDraft({document: item, name: item.name})}
            >
              {t("重命名")}
            </Button>
          )}
          {canWrite && (
            <Button
              type="text"
              size="small"
              disabled={busy}
              icon={<FolderInput size={14} aria-hidden="true" />}
              onClick={() => setFolderDraft({kind: "move", document: item, path: item.folder_path ?? ""})}
            >
              {t("移动到目录")}
            </Button>
          )}
          {(item.index_status === "failed" || item.update_status === "failed") && (
            <Button
              type="text"
              size="small"
              disabled={!canWrite || busy}
              onClick={() => void reindexDocument(item)}
            >
              {t("重试")}
            </Button>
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
                <Button type="text" size="small" disabled={busy}>
                  {t("替换文档")}
                </Button>
              </Upload>
              {!item.update_status && (
                <Button type="text" size="small" disabled={busy} onClick={() => void reindexDocument(item)}>
                  {t("重建索引")}
                </Button>
              )}
            </>
          )}
          <Button
            type="text"
            danger
            size="small"
            disabled={!canWrite || busy || item.update_status === "pending"}
            onClick={() => void removeDocument(item)}
          >
            {t("删除")}
          </Button>
        </Space>
      ),
    },
  ];

  return (
    <div className="workspace-page knowledge-page">
      <section className="knowledge-list-panel">
        {canWrite && (
          <div className="knowledge-list-toolbar">
            <UiButton variant="primary" disabled={busy} onClick={() => openBaseForm(null)}>
              <Plus className="workspace-tab-icon" aria-hidden="true" />
              {t("新建知识库")}
            </UiButton>
          </div>
        )}
        <div className="knowledge-grid" aria-label={t("知识库")} aria-busy={loading}>
          {shownBases.map((base) => {
            const counts = base.document_counts;
            const empty = counts?.total === 0;
            const failures = (counts?.failed ?? 0) + (counts?.update_failed ?? 0);
            return (
              <article className="knowledge-card" key={base.id}>
                <ShadButton
                  type="button"
                  className="knowledge-card-title"
                  onClick={() => openDocuments(base)}
                >
                  <span className="knowledge-card-icon">
                    <Database size={18} aria-hidden="true" />
                  </span>
                  <strong>{base.name}</strong>
                </ShadButton>
                {base.sensitivity && base.sensitivity !== "L1" && (
                  <Tag color={base.sensitivity === "L4" ? "error" : "warning"}>{base.sensitivity}</Tag>
                )}
                {base.description && <p>{base.description}</p>}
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
                            <button
                              type="button"
                              className="knowledge-count-link"
                              onClick={() => openDocuments(base, true)}
                            >
                              {failures}
                            </button>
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
        width="min(720px, 100vw)"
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
            {(focusedHere?.source || focusedHere?.sourceUnavailable) && (
              <section className="knowledge-drawer-section">
                <h2>{focusedHere.document.name}</h2>
                {focusedHere.sourceUnavailable && (
                  <p role="status">{t("引用片段已不可用，可能已被重新索引。")}</p>
                )}
                {focusedHere.source?.items.map((item) => (
                  <div key={item.seq}>
                    <Typography.Text strong>
                      {t("片段 {0}", item.seq)}
                      {item.page_number && ` · ${t("第 {0} 页", item.page_number)}`}
                      {item.seq === focusedHere.source?.seq && t("· 引用")}
                    </Typography.Text>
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
                <Space wrap>
                  {canWrite && selected.chunk_count > 0 && (
                    <Button size="small" disabled={busy} onClick={() => void reindexBase(selected.id)}>
                      {t("重建整库向量")}
                    </Button>
                  )}
                  {!!selected.document_counts?.ready && (
                    <Button
                      size="small"
                      onClick={() => searchSection.current?.scrollIntoView({block: "start"})}
                    >
                      {t("检索测试")}
                    </Button>
                  )}
                  {canWrite && !failedOnly && (
                    <Button
                      size="small"
                      icon={<FolderPlus size={15} aria-hidden="true" />}
                      disabled={busy}
                      onClick={() =>
                        setFolderDraft({kind: "create", baseId: selected.id, parent: folder ?? "", path: ""})
                      }
                    >
                      {t("新建文件夹")}
                    </Button>
                  )}
                  {canWrite && isTauri() && (
                    <Button
                      size="small"
                      icon={<FolderOpen size={15} />}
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
                      icon={<RefreshCw size={15} aria-hidden="true" />}
                      onClick={() => setSyncTarget({baseId: selected.id, parent: folder ?? ""})}
                    >
                      {t("同步本地文件夹")}
                    </Button>
                  )}
                  {canWrite && (
                    <Upload {...uploadProps}>
                      <Button type="primary" size="small" icon={<UploadIcon size={15} />} loading={busy}>
                        {t("上传文件")}
                      </Button>
                    </Upload>
                  )}
                </Space>
              </div>
              <small className="muted">
                {t("块数")} {selected.chunk_count} · {t("嵌入模型")} {selected.embedding_model}
              </small>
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
                        {summary.failed.map(({source, reason}, index) => (
                          <li key={index}>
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
                  <Button size="small" disabled={busy} onClick={() => setImportSummary(null)}>
                    {t("关闭导入结果")}
                  </Button>
                </div>
              )}
              {canWrite && !!selected.document_counts?.ready && chatAgent && (
                <Space wrap>
                  <label>
                    {t("Agent")}{" "}
                    <select value={chatAgent.id} onChange={(event) => setChatAgentId(event.target.value)}>
                      {chatAgents.map((agent) => (
                        <option key={agent.id} value={agent.id}>
                          {agent.name}
                        </option>
                      ))}
                    </select>
                  </label>
                  <Button
                    size="small"
                    disabled={busy || chatBusy}
                    onClick={() => void chatWithBase(selected.id, chatAgent.id)}
                  >
                    {t("用此库对话")}
                  </Button>
                </Space>
              )}
              {failedOnly && (
                <Button size="small" onClick={() => setFailedOnly(false)}>
                  {t("查看全部文档")}
                </Button>
              )}
              {canWrite && (
                <ShadCollapsible className="knowledge-import">
                  <ShadCollapsibleTrigger>{t("粘贴文本导入")}</ShadCollapsibleTrigger>
                  <ShadCollapsibleContent className="stack">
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
                  </ShadCollapsibleContent>
                </ShadCollapsible>
              )}
              {!failedOnly && (folders.length > 0 || folder !== null) && (
                <div className="knowledge-folder-browser">
                  <nav aria-label={t("知识库目录")}>
                    <Button
                      type="text"
                      size="small"
                      aria-current={folder === null ? "page" : undefined}
                      onClick={() => browseFolder(null)}
                    >
                      {t("全部文档")}
                    </Button>
                    <Button
                      type="text"
                      size="small"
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
                        <Button
                          key={child.path}
                          size="small"
                          disabled={busy}
                          icon={<FolderOpen size={15} aria-hidden="true" />}
                          onClick={() => browseFolder(child.path)}
                        >
                          {child.name}
                        </Button>
                      ))}
                    </div>
                  )}
                </div>
              )}
              <Table<KnowledgeDocument>
                rowKey="id"
                size="small"
                columns={columns}
                dataSource={shownDocuments}
                loading={loading}
                pagination={false}
                scroll={{x: 480}}
                rowClassName={(item) => (focusedHere?.document.id === item.id ? "search-match" : "")}
                locale={{
                  emptyText: (
                    <Empty
                      image={Empty.PRESENTED_IMAGE_SIMPLE}
                      description={t(folder !== null ? "该目录没有直接包含的文档。" : "该知识库还没有文档。")}
                    />
                  ),
                }}
              />
              {(documentOffset > 0 || documentTotal > documentPageSize) && (
                <div className="knowledge-document-pagination">
                  <Button
                    size="small"
                    disabled={!documentOffset || busy}
                    onClick={() => setDocumentOffset(Math.max(0, documentOffset - documentPageSize))}
                  >
                    {t("上一页")}
                  </Button>
                  <Button
                    size="small"
                    disabled={documentOffset + documentPageSize >= documentTotal || busy}
                    onClick={() => setDocumentOffset(documentOffset + documentPageSize)}
                  >
                    {t("下一页")}
                  </Button>
                </div>
              )}
              {canWrite && (
                <small className="muted">
                  {t("支持 .txt / .md / .csv / .log / .html / .pdf / .docx / .xlsx / 图片，单文件上限 5 MB")}
                </small>
              )}
            </section>
            <section className="knowledge-drawer-section" ref={searchSection}>
              <h2>{t("检索测试")}</h2>
              <details>
                <summary>{t("按文档元数据筛选")}</summary>
                <Space wrap>
                  <Input
                    aria-label={t("分类")}
                    placeholder={t("分类")}
                    value={categoryFilter}
                    maxLength={120}
                    onChange={(event) => setCategoryFilter(event.target.value)}
                  />
                  <Input
                    aria-label={t("来源")}
                    placeholder={t("来源")}
                    value={sourceFilter}
                    maxLength={500}
                    onChange={(event) => setSourceFilter(event.target.value)}
                  />
                </Space>
              </details>
              <Input.Search
                value={query}
                allowClear
                placeholder={t("例如 预算超支怎么办")}
                enterButton={t("测试")}
                loading={busy}
                onChange={(event) => setQuery(event.target.value)}
                onSearch={() => void runSearch()}
              />

              {diagnostics && (
                <details>
                  <summary>{t("检索诊断")}</summary>
                  <p>
                    {t(
                      "扫描 {0} 个片段，召回 {1} 个候选",
                      diagnostics.scanned_chunks,
                      diagnostics.candidates,
                    )}
                  </p>
                  {!!diagnostics.indexed_candidates && (
                    <p>{t("关键词索引额外召回 {0} 个片段", diagnostics.indexed_candidates)}</p>
                  )}
                  {!!diagnostics.vector_indexed_candidates && (
                    <p>{t("向量索引额外召回 {0} 个片段", diagnostics.vector_indexed_candidates)}</p>
                  )}
                  {diagnostics.scan_truncated && (
                    <p role="status">{t("基础扫描已到上限，仍可能遗漏未召回的片段。")}</p>
                  )}
                  {diagnostics.mode === "hybrid" && (
                    <p>
                      {t(
                        "关键词候选 {0}，向量候选 {1}",
                        diagnostics.keyword_candidates ?? 0,
                        diagnostics.semantic_candidates ?? 0,
                      )}
                    </p>
                  )}
                  <p>
                    {t(
                      "扫描 {0} ms，向量化 {1} ms，排序 {2} ms",
                      diagnostics.scan_ms,
                      diagnostics.embedding_ms,
                      diagnostics.ranking_ms,
                    )}
                  </p>
                  {diagnostics.rerank_status === "applied" && (
                    <p>{t("重排 {0} ms", diagnostics.rerank_ms ?? 0)}</p>
                  )}
                  {diagnostics.rerank_status === "fallback" && <p>{t("重排不可用，已使用初始排名。")}</p>}
                </details>
              )}
              {hits.length > 0 && (
                <List
                  size="small"
                  className="knowledge-hits"
                  dataSource={hits}
                  header={<Typography.Text strong>{t("命中")}</Typography.Text>}
                  renderItem={(hit, index) => (
                    <List.Item key={`${hit.document_id}-${hit.seq}`}>
                      <div>
                        <Space size={8}>
                          <Typography.Text strong>
                            #{index + 1} · {hit.document}
                          </Typography.Text>
                          <Typography.Text type="secondary">
                            {t("相关度")} {hit.score}
                          </Typography.Text>
                          {diagnostics?.hits?.[index]?.keyword_rank && (
                            <Typography.Text type="secondary">
                              {t("关键词排名 {0}", diagnostics.hits[index].keyword_rank)}
                            </Typography.Text>
                          )}
                          {diagnostics?.hits?.[index]?.semantic_rank && (
                            <Typography.Text type="secondary">
                              {t("向量排名 {0}", diagnostics.hits[index].semantic_rank)}
                            </Typography.Text>
                          )}
                          <Button size="small" disabled={busy} onClick={() => void openPassage(hit)}>
                            {t("查看上下文")}
                          </Button>
                        </Space>
                        <pre className="payload">{hit.text}</pre>
                        {passage?.hit === hit && (
                          <div aria-label={t("文档上下文")}>
                            {passage.items.map((item) => (
                              <div key={item.seq}>
                                <Typography.Text strong>
                                  {t("片段 {0}", item.seq)}
                                  {item.page_number && ` · ${t("第 {0} 页", item.page_number)}`}
                                  {item.seq === hit.seq && t(" · 命中")}
                                </Typography.Text>
                                <pre className="payload">{item.text}</pre>
                              </div>
                            ))}
                            <Button size="small" onClick={() => setPassage(null)}>
                              {t("收起上下文")}
                            </Button>
                            <KnowledgeOriginal
                              baseId={selected.id}
                              id={hit.document_id}
                              name={hit.document}
                              pageNumber={passage.items.find((item) => item.seq === hit.seq)?.page_number}
                            />
                          </div>
                        )}
                      </div>
                    </List.Item>
                  )}
                />
              )}
              {searched && !hits.length && (
                <Empty
                  image={Empty.PRESENTED_IMAGE_SIMPLE}
                  description={t("未找到相关片段。请检查文档是否可检索，或尝试原文关键词。")}
                />
              )}
            </section>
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
      <Dialog
        open={folderDraft !== null}
        title={t(folderDraft?.kind === "move" ? "移动到目录" : "新建文件夹")}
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
            ) : (
              <small className="muted">{folderDraft.document.name}</small>
            )}
            <label>
              {t(folderDraft.kind === "create" ? "文件夹名称" : "目标目录")}
              <UiInput
                value={folderDraft.path}
                maxLength={1024}
                disabled={busy}
                placeholder={folderDraft.kind === "move" ? t("留空表示根目录") : undefined}
                onChange={(event) => setFolderDraft({...folderDraft, path: event.target.value})}
              />
            </label>
            {folderDraft.kind === "move" && (
              <small className="muted">{t("使用 / 分隔层级，目标目录不存在时会创建。")}</small>
            )}
            <UiButton
              type="submit"
              variant="primary"
              disabled={
                busy ||
                (folderDraft.kind === "create"
                  ? !folderDraft.path.trim()
                  : folderDraft.path.trim() === (folderDraft.document.folder_path ?? ""))
              }
            >
              {t("保存")}
            </UiButton>
          </form>
        )}
      </Dialog>
      <Dialog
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
              <UiInput
                required
                value={renameDraft.name}
                maxLength={200}
                disabled={busy}
                onChange={(event) => setRenameDraft({...renameDraft, name: event.target.value})}
              />
            </label>
            <UiButton
              type="submit"
              variant="primary"
              disabled={
                busy || !renameDraft.name.trim() || renameDraft.name.trim() === renameDraft.document.name
              }
            >
              {t("保存")}
            </UiButton>
          </form>
        )}
      </Dialog>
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
      <Dialog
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
              <UiInput
                value={metadataDraft.category}
                maxLength={120}
                disabled={busy}
                onChange={(event) => setMetadataDraft({...metadataDraft, category: event.target.value})}
              />
            </label>
            <label>
              {t("来源")}
              <UiInput
                value={metadataDraft.source}
                maxLength={500}
                disabled={busy}
                onChange={(event) => setMetadataDraft({...metadataDraft, source: event.target.value})}
              />
            </label>
            <label>
              {t("数据级别")}
              <select
                value={metadataDraft.sensitivity}
                disabled={busy}
                onChange={(event) =>
                  setMetadataDraft({...metadataDraft, sensitivity: event.target.value as SensitivityLevel})
                }
              >
                {(["L1", "L2", "L3", "L4"] as SensitivityLevel[]).map((level) => (
                  <option key={level} value={level}>
                    {level} ·{" "}
                    {t(
                      (
                        {
                          L1: "公开",
                          L2: "内部",
                          L3: "机密",
                          L4: "绝密",
                        } as Record<SensitivityLevel, string>
                      )[level],
                    )}
                  </option>
                ))}
              </select>
              <small className="muted">{t("下调级别会写一条 sensitivity.downgrade 审计。")}</small>
            </label>
            <UiButton type="submit" variant="primary" disabled={busy}>
              {t("保存")}
            </UiButton>
          </form>
        )}
      </Dialog>
      {canWrite && (
        <Dialog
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
              <UiInput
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
              <UiInput
                value={baseDescription}
                disabled={busy}
                maxLength={1000}
                onChange={(event) => setBaseDescription(event.target.value)}
              />
            </label>
            <label>
              {t("数据级别")}
              <select
                value={baseSensitivity}
                disabled={busy}
                onChange={(event) => setBaseSensitivity(event.target.value as SensitivityLevel)}
              >
                {(["L1", "L2", "L3", "L4"] as SensitivityLevel[]).map((level) => (
                  <option key={level} value={level}>
                    {level} ·{" "}
                    {t(
                      (
                        {
                          L1: "公开",
                          L2: "内部",
                          L3: "机密",
                          L4: "绝密",
                        } as Record<SensitivityLevel, string>
                      )[level],
                    )}
                  </option>
                ))}
              </select>
              <small className="muted">{t("其下文档默认继承这个级别；级别参与外发与授权判定。")}</small>
            </label>{" "}
            {!editingBase && (
              <fieldset className="knowledge-access knowledge-create-sources" disabled={busy}>
                <legend>{t("添加资料（可选）")}</legend>
                <Space wrap className="knowledge-source-actions">
                  <Upload
                    accept={acceptedKnowledgeFiles}
                    multiple
                    disabled={busy}
                    showUploadList={false}
                    beforeUpload={(file) => {
                      setCreateFiles((items) => [...items, file]);
                      return false;
                    }}
                  >
                    <Button size="small" icon={<UploadIcon size={15} aria-hidden="true" />}>
                      {t("选择文件")}
                    </Button>
                  </Upload>
                  {isTauri() && (
                    <Button
                      size="small"
                      icon={<FolderOpen size={15} aria-hidden="true" />}
                      onClick={() => void selectLocalDirectory()}
                    >
                      {t("选择目录")}
                    </Button>
                  )}
                  <Button
                    size="small"
                    icon={<ClipboardPaste size={15} aria-hidden="true" />}
                    onClick={() => setCreateTextOpen(true)}
                  >
                    {t("粘贴文本")}
                  </Button>
                </Space>
                {!!importTotal && <small className="muted">{t("待导入 {0} 项", importTotal)}</small>}
                {(createFiles.length > 0 || !!localDirectory?.files.length) && (
                  <ul className="knowledge-source-preview" aria-label={t("待导入文件")}>
                    {createFiles.map((file, index) => (
                      <li key={`file-${index}`}>
                        <span>{file.name}</span>
                        <Button
                          size="small"
                          type="text"
                          onClick={() => setCreateFiles((items) => items.filter((_, i) => i !== index))}
                        >
                          {t("移除")}
                        </Button>
                      </li>
                    ))}
                    {localDirectory?.files.map((file) => (
                      <li key={file.relativePath}>
                        <span>{file.relativePath}</span>
                        <Button
                          size="small"
                          type="text"
                          onClick={() =>
                            setLocalDirectory(
                              (current) =>
                                current && {
                                  ...current,
                                  files: current.files.filter(
                                    (item) => item.relativePath !== file.relativePath,
                                  ),
                                },
                            )
                          }
                        >
                          {t("移除")}
                        </Button>
                      </li>
                    ))}
                  </ul>
                )}
                {(localDirectory?.skippedFiles ?? 0) > 0 && (
                  <details>
                    <summary>{t("已跳过 {0} 项", localDirectory?.skippedFiles ?? 0)}</summary>
                    <ul className="knowledge-source-preview">
                      {localDirectory?.skippedEntries?.map((item) => (
                        <li key={item.relativePath}>
                          {item.relativePath} ·{" "}
                          {t(
                            {
                              symlink: "符号链接",
                              unsupported: "不支持的类型",
                              too_large: "超过 5 MB",
                              file_limit: "超过目录导入数量上限",
                            }[item.reason],
                          )}
                        </li>
                      ))}
                    </ul>
                    {(localDirectory?.skippedEntries?.length ?? 0) < (localDirectory?.skippedFiles ?? 0) && (
                      <small className="muted">{t("部分跳过项未列出。")}</small>
                    )}
                  </details>
                )}
                {createTextOpen && (
                  <div className="stack">
                    <label>
                      {t("文档名称")}
                      <UiInput
                        value={createTextName}
                        maxLength={200}
                        onChange={(event) => setCreateTextName(event.target.value)}
                      />
                    </label>
                    <label>
                      {t("文本内容")}
                      <Input.TextArea
                        value={createText}
                        rows={3}
                        maxLength={500000}
                        onChange={(event) => setCreateText(event.target.value)}
                      />
                    </label>
                    {textIncomplete && <small className="muted">{t("请同时填写文档名称和正文。")}</small>}
                    <Button
                      size="small"
                      type="text"
                      onClick={() => {
                        setCreateTextOpen(false);
                        setCreateTextName("");
                        setCreateText("");
                      }}
                    >
                      {t("移除文本")}
                    </Button>
                  </div>
                )}
              </fieldset>
            )}
            <fieldset className="knowledge-access" disabled={busy}>
              <legend>{t("可检索的 Agent")}</legend>
              <small className="muted">
                {t("这里控制哪些 Agent 可检索此库。成员能否查看文档由知识库访问权限决定。")}
              </small>
              <RadioGroup
                aria-label={t("可检索的 Agent")}
                disabled={busy}
                value={restrictAgents ? "restricted" : "all"}
                onValueChange={(value) => setRestrictAgents(value === "restricted")}
              >
                <label>
                  <RadioGroupItem value="all" />
                  {t("所有 Agent")}
                </label>
                <label>
                  <RadioGroupItem value="restricted" />
                  {t("仅指定 Agent")}
                </label>
              </RadioGroup>
              {restrictAgents && (
                <div className="knowledge-agent-options">
                  {agentOptions.map(({id, name}) => {
                    const checked = allowedAgentIds.includes(id);
                    return (
                      <label key={id}>
                        <ShadCheckbox
                          checked={checked}
                          disabled={busy || (!checked && allowedAgentIds.length >= 50)}
                          onCheckedChange={(next) =>
                            setAllowedAgentIds((ids) =>
                              next ? [...ids, id] : ids.filter((item) => item !== id),
                            )
                          }
                        />
                        {name}
                      </label>
                    );
                  })}
                  {!allowedAgentIds.length && <small>{t("请选择至少一个 Agent。")}</small>}
                  {allowedAgentIds.length >= 50 && <small>{t("最多可选择 50 个 Agent。")}</small>}
                </div>
              )}
            </fieldset>
            <div className="ui-dialog-actions">
              <UiButton disabled={busy} onClick={() => setCreateOpen(false)}>
                {t("取消")}
              </UiButton>
              <UiButton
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
              </UiButton>
            </div>
          </form>
        </Dialog>
      )}
      {canWrite && (
        <Dialog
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
            <UiButton disabled={busy} onClick={() => setDeletingBase(null)}>
              {t("取消")}
            </UiButton>
            <UiButton
              variant="danger"
              disabled={busy || !deletingBase}
              onClick={() => {
                if (deletingBase) void removeBase(deletingBase);
              }}
            >
              {t("删除")}
            </UiButton>
          </div>
        </Dialog>
      )}
    </div>
  );
}
