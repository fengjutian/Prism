import {useCallback, useEffect, useRef, useState} from "react";
import {api} from "../../../api";
import type {KnowledgeDocument, KnowledgeFolder} from "../../../types";

export const documentPageSize = 50;

export function useKnowledgeDocuments(selectedId: string, onError: (err: unknown) => void) {
  const selection = useRef(selectedId);
  const [documents, setDocuments] = useState<KnowledgeDocument[]>([]);
  const [folders, setFolders] = useState<KnowledgeFolder[]>([]);
  const [folder, setFolder] = useState<string | null>(null);
  const [documentOffset, setDocumentOffset] = useState(0);
  const [documentTotal, setDocumentTotal] = useState(0);
  const documentRequest = useRef(0);
  const documentsError = useRef(false);
  const [failedOnly, setFailedOnly] = useState(false);
  const documentView = useRef({folder, documentOffset, failedOnly});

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
        documentsError.current = false;
      } catch (err) {
        if (requestId === documentRequest.current && !documentsError.current) {
          documentsError.current = true;
          onError(err);
        }
      }
    },
    [onError],
  );

  useEffect(() => {
    selection.current = selectedId;
    documentView.current = {folder, documentOffset, failedOnly};
    void reloadDocuments(selectedId);
  }, [selectedId, folder, documentOffset, failedOnly, reloadDocuments]);

  return {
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
  };
}
