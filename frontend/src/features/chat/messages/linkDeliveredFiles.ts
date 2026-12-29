import type {ToolResultEntry} from "../../../types";

// Match only filenames returned by the current run. The protected download
// handler still checks access and handles the desktop save dialog.
export function linkDeliveredFiles(content: string, results: readonly ToolResultEntry[]) {
  const files = new Map<string, string>();
  for (const {status, result} of results) {
    if (status !== "succeeded" || !result || typeof result !== "object") continue;
    const {artifact_id: id, filename} = result as Record<string, unknown>;
    if (typeof id === "string" && /^[a-zA-Z0-9_-]+$/.test(id) && typeof filename === "string")
      files.set(filename, id);
  }
  if (!files.size || content.includes("```") || content.includes("~~~")) return content;
  return content.replace(
    /(?<![\x60[])\x60([\p{L}\p{N}_ .-]+\.[a-zA-Z0-9]+)\x60(?![\x60\]])/gu,
    (raw, name: string) => {
      const id = files.get(name);
      return id ? `[${name}](/api/v1/artifacts/${id}/download)` : raw;
    },
  );
}
