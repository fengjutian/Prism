import type {KnowledgeFolderSyncEntry} from "../../../types";
import type {LocalKnowledgeDirectory} from "../local-files/localDirectory";

export interface SyncFile {
  relativePath: string;
  digest: string;
}

export async function sha256(bytes: BufferSource): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  return Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, "0")).join("");
}

export function planFolderSync(
  directory: LocalKnowledgeDirectory,
  files: SyncFile[],
  previous: KnowledgeFolderSyncEntry[],
  readFailures: boolean,
) {
  const entries = new Map(previous.map((entry) => [entry.sync_relative_path, entry]));
  const observed = new Set(directory.files.map((file) => file.relativePath));
  const skipped = directory.skippedEntries ?? [];
  const deletionBlocked = directory.truncated || readFailures || directory.skippedFiles > skipped.length;
  const added: SyncFile[] = [];
  const changed: SyncFile[] = [];
  let unchanged = 0;
  for (const file of files) {
    const entry = entries.get(file.relativePath);
    if (!entry) added.push(file);
    else if (
      entry.sync_digest !== file.digest ||
      entry.index_status === "failed" ||
      entry.update_status === "failed"
    )
      changed.push(file);
    else unchanged += 1;
  }
  const removed = deletionBlocked
    ? []
    : previous.filter(
        (entry) =>
          !observed.has(entry.sync_relative_path) &&
          !skipped.some(
            (item) =>
              entry.sync_relative_path === item.relativePath ||
              entry.sync_relative_path.startsWith(`${item.relativePath}/`),
          ),
      );
  return {added, changed, unchanged, removed, deletionBlocked};
}
