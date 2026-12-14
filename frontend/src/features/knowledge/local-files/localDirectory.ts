import {isTauri} from "../../../desktop/runtime";

export interface LocalKnowledgeFile {
  relativePath: string;
  size: number;
}

export interface LocalKnowledgeDirectory {
  path: string;
  files: LocalKnowledgeFile[];
  skippedFiles: number;
  skippedEntries?: {relativePath: string; reason: "symlink" | "unsupported" | "too_large" | "file_limit"}[];
  truncated: boolean;
}

export async function chooseKnowledgeDirectory(): Promise<LocalKnowledgeDirectory | null> {
  if (!isTauri()) return null;
  const {invoke} = await import("@tauri-apps/api/core");
  return invoke<LocalKnowledgeDirectory | null>("choose_knowledge_directory");
}

export async function readLocalKnowledgeFile(root: string, relativePath: string): Promise<ArrayBuffer> {
  const {invoke} = await import("@tauri-apps/api/core");
  const bytes = await invoke<number[]>("read_local_knowledge_file", {request: {root, relativePath}});
  return Uint8Array.from(bytes).buffer;
}

export function localKnowledgeDestination(
  relativePath: string,
  parentFolder = "",
): {filename: string; folderPath: string} {
  const parts = relativePath.split("/");
  const name = parts.pop() ?? "";
  const folderPath = [parentFolder, ...parts].filter(Boolean).join("/");
  if (name.length <= 200) return {filename: name, folderPath};
  const dot = name.lastIndexOf(".");
  const extension = dot < 0 ? "" : name.slice(dot);
  return {filename: `${name.slice(0, 200 - extension.length)}${extension}`, folderPath};
}
