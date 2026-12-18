import {api} from "../../../api";

/** 工作区里的相对路径都映射到这个虚拟源，用来做 URL 解析（不会真的发请求）。 */
const WORKSPACE_ORIGIN = "http://workspace.local";
/** 一次预览最多内联多少个工作区资源，避免一个引用很多的页面把内存打满。 */
const MAX_ASSETS = 60;
/** 单个资源的上限：超过就保留原 URL，让浏览器自己处理（通常就是 404）。 */
const MAX_ASSET_BYTES = 6 * 1024 * 1024;
/** 整页内联资源的总预算，避免一页引用几十张大图把内存打满。 */
const MAX_TOTAL_BYTES = 24 * 1024 * 1024;

const MIME_TYPES: Record<string, string> = {
  css: "text/css",
  js: "text/javascript",
  mjs: "text/javascript",
  cjs: "text/javascript",
  json: "application/json",
  map: "application/json",
  html: "text/html",
  htm: "text/html",
  svg: "image/svg+xml",
  png: "image/png",
  jpg: "image/jpeg",
  jpeg: "image/jpeg",
  gif: "image/gif",
  webp: "image/webp",
  avif: "image/avif",
  bmp: "image/bmp",
  ico: "image/x-icon",
  woff: "font/woff",
  woff2: "font/woff2",
  ttf: "font/ttf",
  otf: "font/otf",
  eot: "application/vnd.ms-fontobject",
  mp4: "video/mp4",
  webm: "video/webm",
  ogv: "video/ogg",
  mp3: "audio/mpeg",
  wav: "audio/wav",
  ogg: "audio/ogg",
};

export function mimeTypeForPath(path: string): string {
  const name = path.replace(/\\/g, "/").split("/").pop() ?? path;
  const dot = name.lastIndexOf(".");
  const extension = dot > 0 ? name.slice(dot + 1).toLowerCase() : "";
  return MIME_TYPES[extension] ?? "application/octet-stream";
}

/**
 * 把 HTML/CSS 里的相对引用解析成工作区相对路径。
 *
 * 绝对 URL、`data:`、`blob:`、`#fragment` 都返回 null：它们不需要（也不能）
 * 从工作区取内容。根路径 `/a/b.png` 按工作区根目录解析。
 */
export function resolveWorkspacePath(basePath: string, reference: string): string | null {
  const value = reference.trim();
  if (!value || value.startsWith("#") || /^(?:[a-z][a-z0-9+.-]*:|\/\/)/i.test(value)) return null;
  const directory = basePath.includes("/") ? basePath.slice(0, basePath.lastIndexOf("/") + 1) : "";
  try {
    const url = new URL(value, `${WORKSPACE_ORIGIN}/${directory}`);
    if (url.origin !== WORKSPACE_ORIGIN) return null;
    const path = decodeURIComponent(url.pathname.replace(/^\/+/, ""));
    return path || null;
  } catch {
    return null;
  }
}

function base64(bytes: Uint8Array): string {
  const chunk = 0x8000;
  let binary = "";
  for (let index = 0; index < bytes.length; index += chunk) {
    binary += String.fromCharCode(...bytes.subarray(index, index + chunk));
  }
  return btoa(binary);
}

export function dataUrlForBytes(bytes: Uint8Array, mime: string): string {
  return `data:${mime};base64,${base64(bytes)}`;
}

function createLoader(load: (path: string) => Promise<Blob | null>) {
  const blobs = new Map<string, Promise<Blob | null>>();
  let requests = 0;
  let bytes = 0;

  function blob(path: string): Promise<Blob | null> {
    const cached = blobs.get(path);
    if (cached) return cached;
    if (requests >= MAX_ASSETS) return Promise.resolve(null);
    requests += 1;
    const task = load(path).catch(() => null);
    blobs.set(path, task);
    return task;
  }

  async function dataUrl(path: string): Promise<string | null> {
    const file = await blob(path);
    if (!file || file.size > MAX_ASSET_BYTES || bytes + file.size > MAX_TOTAL_BYTES) return null;
    bytes += file.size;
    if (mimeTypeForPath(path) !== "text/css") {
      return dataUrlForBytes(new Uint8Array(await file.arrayBuffer()), mimeTypeForPath(path));
    }
    const css = await inlineCss(path, await file.text(), dataUrl);
    return dataUrlForBytes(new TextEncoder().encode(css), "text/css");
  }

  return {dataUrl};
}

const URL_PATTERN = /url\(\s*(['"]?)([^'")]+)\1\s*\)/gi;

/** 把 CSS 里的相对 `url(...)` 换成 data URL；远程地址和 CSS 嵌套保持原样。 */
async function inlineCss(
  cssPath: string,
  css: string,
  load: (path: string) => Promise<string | null>,
): Promise<string> {
  const replacements = new Map<string, string>();
  const jobs: Promise<void>[] = [];
  for (const match of css.matchAll(new RegExp(URL_PATTERN))) {
    const reference = match[2].trim();
    if (replacements.has(reference)) continue;
    replacements.set(reference, "");
    const path = resolveWorkspacePath(cssPath, reference);
    // CSS 再引 CSS 会形成递归，直接留给浏览器。
    if (!path || mimeTypeForPath(path) === "text/css") continue;
    jobs.push(
      load(path).then((dataUrl) => {
        if (dataUrl) replacements.set(reference, dataUrl);
      }),
    );
  }
  await Promise.all(jobs);
  return css.replace(new RegExp(URL_PATTERN), (whole, _quote, reference: string) => {
    const dataUrl = replacements.get(reference.trim());
    return dataUrl ? `url("${dataUrl}")` : whole;
  });
}

/**
 * 生成可以直接塞进 sandbox iframe 的 HTML。
 *
 * 关键点是把相对资源（样式、脚本、图片、字体）读出来换成 data URL：
 * iframe 用 `srcDoc` 渲染，没有可用的 base URL，不内联就全是 404。
 * 远程 http(s) 地址原样保留，由浏览器自己加载。
 *
 * 没有本地资源加载器时（例如爬虫保存的原始 HTML），可通过 baseUrl 保留相对引用的原站点基准。
 */
export async function buildHtmlPreview(
  htmlPath: string,
  html: string,
  loadAsset: ((path: string) => Promise<Blob | null>) | null = null,
  baseUrl?: string,
): Promise<string> {
  const doc = new DOMParser().parseFromString(html, "text/html");
  const head = doc.head;

  const charset = doc.querySelector("meta[charset]");
  if (charset) charset.setAttribute("charset", "utf-8");
  else {
    const meta = doc.createElement("meta");
    meta.setAttribute("charset", "utf-8");
    head.prepend(meta);
  }

  // 页面里的链接点开时不要顶掉预览本身，统一开新窗口。
  const base = doc.querySelector("base");
  if (base) {
    base.setAttribute("target", "_blank");
    if (baseUrl) base.setAttribute("href", baseUrl);
  } else {
    const element = doc.createElement("base");
    element.setAttribute("target", "_blank");
    if (baseUrl) element.setAttribute("href", baseUrl);
    head.prepend(element);
  }

  const loader = createLoader(loadAsset ?? (() => Promise.resolve(null)));
  const jobs: Promise<void>[] = [];
  const inlineAttribute = (element: Element, attribute: string) => {
    const value = element.getAttribute(attribute);
    if (!value) return;
    const path = resolveWorkspacePath(htmlPath, value);
    if (!path) return;
    jobs.push(
      loader.dataUrl(path).then((dataUrl) => {
        if (dataUrl) element.setAttribute(attribute, dataUrl);
      }),
    );
  };

  for (const element of doc.querySelectorAll(
    "img[src], script[src], source[src], video[src], audio[src], input[type=image][src], embed[src]",
  )) {
    inlineAttribute(element, "src");
  }
  for (const element of doc.querySelectorAll("video[poster]")) {
    inlineAttribute(element, "poster");
  }
  for (const element of doc.querySelectorAll("link[href]")) {
    const rel = (element.getAttribute("rel") ?? "").toLowerCase();
    if (rel.includes("stylesheet") || rel.includes("icon")) inlineAttribute(element, "href");
  }
  for (const element of doc.querySelectorAll("style")) {
    const css = element.textContent ?? "";
    if (!css) continue;
    jobs.push(
      inlineCss(htmlPath, css, loader.dataUrl).then((next) => {
        element.textContent = next;
      }),
    );
  }

  await Promise.all(jobs);
  return `<!DOCTYPE html>\n${doc.documentElement.outerHTML}`;
}

export function buildWorkspaceHtmlPreview(agentId: string, htmlPath: string, html: string): Promise<string> {
  return buildHtmlPreview(htmlPath, html, (path) => api.workspaceFile(agentId, path));
}
