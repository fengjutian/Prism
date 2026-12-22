import type {components} from "../api/schema";
import type {
  IndexJob,
  KnowledgeBase,
  KnowledgeDocument,
  KnowledgeGraphAlias,
  KnowledgeGraphAliasPreview,
  KnowledgeGraphAliasSuggestion,
  KnowledgeGraphCommunity,
  KnowledgeGraphEntityDetail,
  KnowledgeGraphSearchOptions,
  KnowledgeGraphSearchResponse,
  KnowledgeGraphStatus,
  KnowledgeGraphView,
  KnowledgeSearchResponse,
  OcrStatus,
  Page,
} from "../types";
import {getApiBase} from "./config";
import {ApiError, authedInit, describeError, request, tokenStore} from "./transport";

async function uploadKnowledgeFile<T>(path: string, file: File, fields?: Record<string, string>): Promise<T> {
  const body = new FormData();
  body.append("file", file);
  for (const [key, value] of Object.entries(fields ?? {})) body.append(key, value);
  const res = await fetch(`${getApiBase()}${path}`, authedInit({method: "POST", body}, tokenStore.get()));
  if (!res.ok) throw new ApiError(await describeError(res), res.status);
  return res.json() as Promise<T>;
}

export const knowledgeApi = {
  managedVersions: (baseId: string) =>
    request<{generation: number; model: string; active: boolean}[]>(
      `/knowledge-bases/${encodeURIComponent(baseId)}/managed-index`,
    ),
  activateManagedVersion: (baseId: string, generation: number) =>
    request<{generation: number}>(
      `/knowledge-bases/${encodeURIComponent(baseId)}/managed-index/${generation}`,
      {
        method: "POST",
      },
    ),
  knowledgeBases: () => request<Page<KnowledgeBase>>("/knowledge-bases"),
  knowledgeBase: (id: string) => request<KnowledgeBase>(`/knowledge-bases/${encodeURIComponent(id)}`),
  createKnowledgeBase: (data: {name: string; description?: string; allowed_agent_ids?: string[]}) =>
    request<KnowledgeBase>("/knowledge-bases", {method: "POST", body: JSON.stringify(data)}),
  updateKnowledgeBase: (
    id: string,
    data: {name: string; description: string; allowed_agent_ids?: string[]},
  ) =>
    request<KnowledgeBase>(`/knowledge-bases/${encodeURIComponent(id)}`, {
      method: "PATCH",
      body: JSON.stringify(data),
    }),
  deleteKnowledgeBase: (id: string) => request<void>(`/knowledge-bases/${id}`, {method: "DELETE"}),
  knowledgeDocuments: (baseId: string, failedOnly = false, folder?: string, offset = 0) => {
    const params = new URLSearchParams();
    if (failedOnly) params.set("failed_only", "true");
    if (folder !== undefined) params.set("folder", folder);
    if (offset) params.set("offset", String(offset));
    return request<Page<KnowledgeDocument>>(
      `/knowledge-bases/${encodeURIComponent(baseId)}/documents${params.size ? `?${params}` : ""}`,
    );
  },
  knowledgeFolders: (baseId: string, folder: string) =>
    request<import("../types").KnowledgeFolder[]>(
      `/knowledge-bases/${encodeURIComponent(baseId)}/folders?folder=${encodeURIComponent(folder)}`,
    ),
  knowledgeFolderSyncEntries: (baseId: string, sourceKey: string, offset: number) =>
    request<Page<import("../types").KnowledgeFolderSyncEntry>>(
      `/knowledge-bases/${encodeURIComponent(baseId)}/folder-sync/${encodeURIComponent(sourceKey)}?offset=${offset}`,
    ),
  syncKnowledgeFolderFile: (
    baseId: string,
    sourceKey: string,
    relativePath: string,
    parentFolder: string,
    file: File,
  ) =>
    uploadKnowledgeFile<{document_id: string; status: "queued" | "unchanged"}>(
      `/knowledge-bases/${encodeURIComponent(baseId)}/folder-sync/${encodeURIComponent(sourceKey)}/files`,
      file,
      {relative_path: relativePath, parent_folder: parentFolder},
    ),
  removeKnowledgeFolderSyncFile: (
    baseId: string,
    sourceKey: string,
    entry: import("../types").KnowledgeFolderSyncEntry,
  ) =>
    request<void>(
      `/knowledge-bases/${encodeURIComponent(baseId)}/folder-sync/${encodeURIComponent(sourceKey)}/files/${encodeURIComponent(entry.id)}?digest=${encodeURIComponent(entry.sync_digest)}`,
      {method: "DELETE"},
    ),
  createKnowledgeFolder: (baseId: string, folderPath: string) =>
    request<import("../types").KnowledgeFolder>(`/knowledge-bases/${encodeURIComponent(baseId)}/folders`, {
      method: "POST",
      body: JSON.stringify({folder_path: folderPath}),
    }),
  moveKnowledgeDocument: (baseId: string, id: string, folderPath: string) =>
    request<KnowledgeDocument>(
      `/knowledge-bases/${encodeURIComponent(baseId)}/documents/${encodeURIComponent(id)}/folder`,
      {method: "PATCH", body: JSON.stringify({folder_path: folderPath})},
    ),
  moveKnowledgeDocumentToBase: (baseId: string, id: string, targetBaseId: string, folderPath: string) =>
    request<KnowledgeDocument>(
      `/knowledge-bases/${encodeURIComponent(baseId)}/documents/${encodeURIComponent(id)}/move`,
      {
        method: "POST",
        body: JSON.stringify({target_base_id: targetBaseId, folder_path: folderPath}),
      },
    ),
  moveKnowledgeFolderToBase: (baseId: string, path: string, targetBaseId: string, targetFolderPath: string) =>
    request<{
      source_base_id: string;
      target_base_id: string;
      source_path: string;
      target_path: string;
      moved_documents: number;
      moved_folders: number;
    }>(`/knowledge-bases/${encodeURIComponent(baseId)}/folders/move`, {
      method: "POST",
      body: JSON.stringify({
        path,
        target_base_id: targetBaseId,
        target_folder_path: targetFolderPath,
      }),
    }),
  renameKnowledgeDocument: (baseId: string, id: string, name: string) =>
    request<KnowledgeDocument>(
      `/knowledge-bases/${encodeURIComponent(baseId)}/documents/${encodeURIComponent(id)}/name`,
      {method: "PATCH", body: JSON.stringify({name})},
    ),
  knowledgeDocumentText: (baseId: string, id: string, signal?: AbortSignal) =>
    request<import("../types").KnowledgeDocumentText>(
      `/knowledge-bases/${encodeURIComponent(baseId)}/documents/${encodeURIComponent(id)}/text`,
      {signal},
    ),
  updateKnowledgeDocumentText: (baseId: string, id: string, content: string, revision: string) =>
    request<IndexJob>(
      `/knowledge-bases/${encodeURIComponent(baseId)}/documents/${encodeURIComponent(id)}/text`,
      {method: "PUT", body: JSON.stringify({content, revision})},
    ),
  knowledgePassages: (baseId: string, documentId: string, seq: number, chunkId?: string) =>
    request<import("../types").KnowledgePassage[]>(
      `/knowledge-bases/${baseId}/documents/${documentId}/passages/${seq}${chunkId ? `?chunk_id=${encodeURIComponent(chunkId)}` : ""}`,
    ),
  knowledgeDocumentChunks: (
    baseId: string,
    documentId: string,
    offset: number,
    limit: number,
    signal?: AbortSignal,
  ) =>
    request<Page<import("../types").KnowledgeChunk>>(
      `/knowledge-bases/${encodeURIComponent(baseId)}/documents/${encodeURIComponent(documentId)}/chunks?offset=${offset}&limit=${limit}`,
      {signal},
    ),
  correctKnowledgeChunk: (baseId: string, documentId: string, chunkId: string, text: string) =>
    request<import("../types").KnowledgeChunk>(
      `/knowledge-bases/${encodeURIComponent(baseId)}/documents/${encodeURIComponent(documentId)}/chunks/${encodeURIComponent(chunkId)}`,
      {method: "PATCH", body: JSON.stringify({text})},
    ),
  knowledgeDocument: (baseId: string, id: string) =>
    request<KnowledgeDocument>(
      `/knowledge-bases/${encodeURIComponent(baseId)}/documents/${encodeURIComponent(id)}`,
    ),
  uploadKnowledgeDocument: (baseId: string, file: File, folderPath?: string) =>
    uploadKnowledgeFile<KnowledgeDocument>(
      `/knowledge-bases/${baseId}/documents/upload`,
      file,
      folderPath ? {folder_path: folderPath} : undefined,
    ),
  replaceKnowledgeDocument: (baseId: string, id: string, file: File) =>
    uploadKnowledgeFile<IndexJob>(
      `/knowledge-bases/${baseId}/documents/${encodeURIComponent(id)}/replace`,
      file,
    ),

  addKnowledgeDocument: (baseId: string, data: {name: string; content: string; folder_path?: string}) =>
    request<KnowledgeDocument>(`/knowledge-bases/${baseId}/documents`, {
      method: "POST",
      body: JSON.stringify(data),
    }),
  reindexKnowledgeDocument: (baseId: string, id: string) =>
    request<components["schemas"]["IndexJobRead"]>(
      `/knowledge-bases/${baseId}/documents/${encodeURIComponent(id)}/reindex`,
      {method: "POST"},
    ),
  reindexKnowledgeBase: (baseId: string) =>
    request<{embedding_model: string; chunk_count: number}>(
      `/knowledge-bases/${encodeURIComponent(baseId)}/reindex`,
      {method: "POST"},
    ),
  knowledgeOriginal: async (baseId: string, id: string, filename: string, signal: AbortSignal) => {
    const path = `/knowledge-bases/${encodeURIComponent(baseId)}/documents/${encodeURIComponent(id)}/original?preview=true`;
    const res = await fetch(`${getApiBase()}${path}`, authedInit({signal}, tokenStore.get()));
    if (res.status === 404) return null;
    if (!res.ok) throw new ApiError(await describeError(res), res.status);
    const disposition = res.headers.get("Content-Disposition") ?? "";
    const encoded = /filename\*=utf-8''([^;]+)/i.exec(disposition)?.[1];
    const quoted = /filename="([^"]+)"/i.exec(disposition)?.[1];
    return {blob: await res.blob(), filename: encoded ? decodeURIComponent(encoded) : (quoted ?? filename)};
  },
  knowledgeIndexJobs: (baseId: string, offset = 0, limit = 50) =>
    request<Page<IndexJob>>(
      `/knowledge-bases/${encodeURIComponent(baseId)}/index-jobs?offset=${offset}&limit=${limit}`,
    ),
  ocrStatus: () => request<OcrStatus>("/knowledge-ocr-status"),
  deleteKnowledgeDocument: (baseId: string, id: string) =>
    request<void>(`/knowledge-bases/${baseId}/documents/${id}`, {method: "DELETE"}),
  updateKnowledgeDocumentMetadata: (
    baseId: string,
    id: string,
    metadata: import("../types").KnowledgeDocumentMetadataUpdate,
  ) =>
    request<KnowledgeDocument>(
      `/knowledge-bases/${encodeURIComponent(baseId)}/documents/${encodeURIComponent(id)}/metadata`,
      {method: "PATCH", body: JSON.stringify(metadata)},
    ),
  searchKnowledge: (
    baseId: string,
    query: string,
    limit = 4,
    includeDiagnostics = false,
    filters?: import("../types").KnowledgeDocumentMetadata,
  ) =>
    request<KnowledgeSearchResponse>(`/knowledge-bases/${baseId}/search`, {
      method: "POST",
      body: JSON.stringify({query, limit, include_diagnostics: includeDiagnostics, filters}),
    }),
  knowledgeGraphStatus: (baseId: string) =>
    request<KnowledgeGraphStatus>(`/knowledge-bases/${encodeURIComponent(baseId)}/graph/status`),
  buildKnowledgeGraph: (baseId: string) =>
    request<import("../types").KnowledgeGraphJob>(
      `/knowledge-bases/${encodeURIComponent(baseId)}/graph/build`,
      {method: "POST"},
    ),
  searchKnowledgeGraph: (
    baseId: string,
    query: string,
    limit = 8,
    options: KnowledgeGraphSearchOptions = {},
  ) =>
    request<KnowledgeGraphSearchResponse>(`/knowledge-bases/${encodeURIComponent(baseId)}/graph/search`, {
      method: "POST",
      body: JSON.stringify({query, limit, ...options}),
    }),
  knowledgeGraphEntity: (baseId: string, name: string) =>
    request<KnowledgeGraphEntityDetail>(
      `/knowledge-bases/${encodeURIComponent(baseId)}/graph/entities?${new URLSearchParams({name})}`,
    ),
  knowledgeGraphCommunities: (baseId: string) =>
    request<KnowledgeGraphCommunity[]>(`/knowledge-bases/${encodeURIComponent(baseId)}/graph/communities`),
  buildKnowledgeGraphCommunities: (baseId: string) =>
    request<import("../types").KnowledgeGraphJob>(
      `/knowledge-bases/${encodeURIComponent(baseId)}/graph/communities/build`,
      {method: "POST"},
    ),
  knowledgeGraphView: (baseId: string, limit = 80) =>
    request<KnowledgeGraphView>(
      `/knowledge-bases/${encodeURIComponent(baseId)}/graph?${new URLSearchParams({limit: String(limit)})}`,
    ),
  knowledgeGraphAliases: (baseId: string) =>
    request<KnowledgeGraphAlias[]>(`/knowledge-bases/${encodeURIComponent(baseId)}/graph/aliases`),
  suggestKnowledgeGraphAliases: (baseId: string, name: string, includeVector = true) =>
    request<KnowledgeGraphAliasSuggestion[]>(
      `/knowledge-bases/${encodeURIComponent(baseId)}/graph/aliases/suggestions?${new URLSearchParams({
        name,
        include_vector: String(includeVector),
      })}`,
    ),
  previewKnowledgeGraphAlias: (baseId: string, aliasName: string, canonicalName: string) =>
    request<KnowledgeGraphAliasPreview>(
      `/knowledge-bases/${encodeURIComponent(baseId)}/graph/aliases/preview`,
      {
        method: "POST",
        body: JSON.stringify({alias_name: aliasName, canonical_name: canonicalName}),
      },
    ),
  upsertKnowledgeGraphAlias: (baseId: string, aliasName: string, canonicalName: string) =>
    request<KnowledgeGraphAlias>(`/knowledge-bases/${encodeURIComponent(baseId)}/graph/aliases`, {
      method: "POST",
      body: JSON.stringify({alias_name: aliasName, canonical_name: canonicalName}),
    }),
  deleteKnowledgeGraphAlias: (baseId: string, aliasKey: string) =>
    request<void>(
      `/knowledge-bases/${encodeURIComponent(baseId)}/graph/aliases/${encodeURIComponent(aliasKey)}`,
      {method: "DELETE"},
    ),
};
