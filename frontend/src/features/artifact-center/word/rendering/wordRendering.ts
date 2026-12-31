import {renderWordDraft} from "../../../../api";
import {isTauri} from "../../../../desktop/runtime";
import {wordPagesPdf} from "./browserPdf";

export type NativeEngine = "word" | "wps" | "libre";
export type Engine = NativeEngine | "server" | "browser" | "auto";
export const nativeOrder: NativeEngine[] = ["word", "wps", "libre"];
const timedOut = new Set<NativeEngine>();

export async function detectEngines() {
  if (!isTauri()) return [];
  try {
    const {invoke} = await import("@tauri-apps/api/core");
    const found = await invoke<string[]>("word_renderers");
    return nativeOrder.filter((name) => found.includes(name));
  } catch {
    return [];
  }
}

async function localPdf(engine: NativeEngine, file: File) {
  const {invoke} = await import("@tauri-apps/api/core");
  const pdf = await invoke<ArrayBuffer>("render_word_local", await file.arrayBuffer(), {
    headers: {"x-prism-engine": engine},
  });
  return engine === "word" ? wordPagesPdf(pdf) : new Blob([pdf], {type: "application/pdf"});
}
export async function resolveRender(
  file: File,
  engine: Engine,
  signal: AbortSignal,
  progress: (name: Engine) => void,
) {
  const plan: Exclude<Engine, "auto">[] =
    engine === "auto"
      ? [...(await detectEngines()).filter((name) => !timedOut.has(name)), "server", "browser"]
      : [engine];
  for (const name of plan) {
    signal.throwIfAborted();
    progress(name);
    if (name === "browser") return {name} as const;
    try {
      const blob = name === "server" ? await renderWordDraft(file, signal) : await localPdf(name, file);
      signal.throwIfAborted();
      if (blob.type !== "application/pdf" || (await blob.slice(0, 5).text()) !== "%PDF-") throw new Error();
      if (name !== "server") timedOut.delete(name);
      return {name, blob} as const;
    } catch (error) {
      if (name !== "server" && String(error).includes("RENDER_TIMEOUT")) timedOut.add(name);
      if (signal.aborted || engine !== "auto") throw error;
    }
  }
  throw new Error();
}

export async function browserPaper(file: Blob) {
  const {renderAsync} = await import("docx-preview");
  const detached = document.implementation.createHTMLDocument("");
  const body = detached.body;
  await renderAsync(await file.arrayBuffer(), body, detached.head, {
    useBase64URL: true,
    renderAltChunks: false,
    ignoreFonts: true,
    breakPages: true,
    ignoreLastRenderedPageBreak: false,
  });
  for (const node of Array.from(detached.querySelectorAll("script,iframe,embed,object,form,base,link,meta")))
    node.remove();
  for (const node of Array.from(detached.querySelectorAll("*"))) {
    for (const attr of Array.from(node.attributes)) {
      if (/^on|href$|^srcdoc$|^action$/i.test(attr.name)) node.removeAttribute(attr.name);
    }
  }
  if (!body.children.length) throw new Error();
  return (
    "<!doctype html><html><head><meta charset=\"utf-8\"><meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; img-src data:; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'\">" +
    detached.head.innerHTML +
    "</head><body>" +
    body.innerHTML +
    "</body></html>"
  );
}
