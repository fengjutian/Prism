import {isTauri} from "../../desktop/runtime";

export interface LocalKnowledgeFile {
  relativePath:string;
  size:number;
}

export interface LocalKnowledgeDirectory {
  path:string;
  files:LocalKnowledgeFile[];
  skippedFiles:number;
  skippedEntries?:{relativePath:string;reason:"symlink"|"unsupported"|"too_large"|"file_limit"}[];
  truncated:boolean;
}

export async function chooseKnowledgeDirectory():Promise<LocalKnowledgeDirectory|null> {
  if(!isTauri()) return null;
  const {invoke}=await import("@tauri-apps/api/core");
  return invoke<LocalKnowledgeDirectory|null>("choose_knowledge_directory");
}

export async function readLocalKnowledgeFile(root:string,relativePath:string):Promise<ArrayBuffer> {
  const {invoke}=await import("@tauri-apps/api/core");
  const bytes=await invoke<number[]>("read_local_knowledge_file",{request:{root,relativePath}});
  return Uint8Array.from(bytes).buffer;
}

/** Keep the relative path visible without letting the server's 200-character cap remove the extension. */
export function localKnowledgeFilename(relativePath:string):string {
  const flattened=relativePath.replaceAll("/","__");
  if(flattened.length<=200) return flattened;
  const dot=flattened.lastIndexOf(".");
  const extension=dot>=0?flattened.slice(dot):"";
  return `${flattened.slice(0,200-extension.length)}${extension}`;
}
