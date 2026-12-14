import {useState} from "react";
import {api} from "../../../api";
import {localKnowledgeDestination, readLocalKnowledgeFile} from "../local-files/localDirectory";

export type ImportSource =
  | {kind: "file"; name: string; file: File}
  | {kind: "directory"; name: string; root: string; relativePath: string; parentFolder?: string}
  | {kind: "text"; name: string; content: string};
type ImportFailure = {source: ImportSource; reason: string};
type ImportSummary = {baseId: string; submitted: number; failed: ImportFailure[]; remaining: number};

export function useKnowledgeImport(
  reloadDocuments: (baseId: string) => Promise<void>,
  reloadBases: () => Promise<void>,
) {
  const [importSummary, setImportSummary] = useState<ImportSummary | null>(null);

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

  return {importSummary, dismissImportSummary: () => setImportSummary(null), submitSources};
}
