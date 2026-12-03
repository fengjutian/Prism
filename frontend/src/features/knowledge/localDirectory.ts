import {isTauri} from "../../desktop/runtime";

export interface LocalKnowledgeFile {
  relativePath:string;
  size:number;
}

export interface LocalKnowledgeDirectory {
  path:string;
  files:LocalKnowledgeFile[];
  skippedFiles:number;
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
