/**
 * 插件自带前端的加载与注册（宿主内 ESM）。
 *
 * 信任模型先说清楚：插件前端与仪表盘**同源同进程**跑在一个 React 树里，
 * 它不是沙箱。装插件是平台超管的动作（服务端本来就把任意代码放上了宿主），
 * 所以这里不假装能隔离，只做三件必须做的事：
 *
 * 1. **单文件 ESM**：模块代码用带 token 的 `fetch` 取回来，再以 blob 形式
 *    `import()`。blob 没有基址，相对 import 会失败——这是刻意的约束，
 *    插件必须打成一个自包含文件（样式内联）。
 * 2. **React 由宿主提供**：`React` / `ReactDOM` / `jsx` / `jsxs` / `Fragment`
 *    同时以全局变量（`window.__OAOS_REACT__` 等）和 `setup(host)` 的入参给出，
 *    插件不该也不需自带 React 副本。
 * 3. **渲染失败必须退回 JSON**：任何一个插件界面抛错，都只影响自己那一块结果，
 *    不能把整段对话打崩（见 `PluginUiBoundary.tsx`）。
 */

import * as React from "react";
import * as ReactDOM from "react-dom/client";
import {Fragment, jsx, jsxs} from "react/jsx-runtime";
import {api, type request, tokenStore} from "../../../api";
import {getApiBase} from "../../../client/config";

export interface PluginRendererProps {
  /** 工具返回值（原样，不做裁剪）。 */
  result: unknown;
  /** 工具名（等于插件名）。 */
  tool: string;
  /** succeeded / failed / denied。 */
  status: string;
}

export type PluginRenderer = React.ComponentType<PluginRendererProps>;

/** `setup(host)` 拿到的宿主能力。故意给得很少：能力越大越难保证不崩。 */
export interface PluginUiHost {
  plugin: string;
  version: string;
  React: typeof React;
  ReactDOM: typeof ReactDOM;
  jsx: typeof jsx;
  jsxs: typeof jsxs;
  Fragment: typeof Fragment;
  registerRenderer(name: string, component: PluginRenderer): void;
}

type Loader = {
  fetchSource?: (url: string) => Promise<string>;
  importModule?: (url: string) => Promise<unknown>;
};

const renderers = new Map<string, PluginRenderer>();
const inFlight = new Map<string, Promise<void>>();
const listeners = new Set<() => void>();

let loader: Loader = {};

/** 测试用：替换取源码 / 导入模块的实现。生产代码不要调用。 */
export function __setPluginUiLoader(next: Loader): void {
  loader = next;
  renderers.clear();
  inFlight.clear();
}

function keyOf(plugin: string, name: string): string {
  // 命名空间是必要的：两个插件都可以注册一个叫 card 的渲染器
  return `${plugin}:${name}`;
}

export function getPluginRenderer(
  plugin: string | undefined,
  name: string | undefined,
): PluginRenderer | undefined {
  if (!plugin || !name) return undefined;
  return renderers.get(keyOf(plugin, name));
}

export function registerPluginRenderer(plugin: string, name: string, component: PluginRenderer): void {
  const clean = name.trim();
  if (!clean || typeof component !== "function") return;
  renderers.set(keyOf(plugin, clean), component);
  for (const listener of listeners) listener();
}

/** 订阅注册表变化：ToolResultView 靠它从「还没加载」切到「渲染插件界面」。 */
export function subscribePluginUi(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

function assetUrl(plugin: string, entry: string): string {
  const base = getApiBase().replace(/\/$/, "");
  const safePath = entry
    .split("/")
    .map((part) => encodeURIComponent(part))
    .join("/");
  return `${base}/tools/plugins/${encodeURIComponent(plugin)}/ui/${safePath}`;
}

/** 安装宿主全局：插件模块可以不用 import 就拿到 React。 */
function installGlobals(): void {
  const scope = window as unknown as Record<string, unknown>;
  scope.__OAOS_REACT__ = React;
  scope.__OAOS_REACT_DOM__ = ReactDOM;
  scope.__OAOS_JSX__ = jsx;
  scope.__OAOS_JSXS__ = jsxs;
  scope.__OAOS_JSX_FRAGMENT__ = Fragment;
}

async function defaultFetchSource(url: string): Promise<string> {
  const token = tokenStore.get();
  const response = await fetch(url, {
    credentials: "include",
    headers: token ? {Authorization: `Bearer ${token}`} : {},
  });
  if (!response.ok) {
    throw new Error(`插件前端加载失败：HTTP ${response.status}`);
  }
  return response.text();
}

async function defaultImportModule(url: string): Promise<unknown> {
  // Vite 需要这个注释才会放过「未知来源的动态 import」
  return import(/* @vite-ignore */ url);
}

/**
 * 加载并执行一个插件的界面模块。同一个 (插件, 入口) 只加载一次；
 * 失败也记住失败，避免每次渲染都重试一个已经坏掉的包。
 */
export function loadPluginUi(plugin: string, entry: string, version = ""): Promise<void> {
  const cacheKey = keyOf(plugin, entry);
  const existing = inFlight.get(cacheKey);
  if (existing) return existing;

  const task = (async () => {
    installGlobals();
    const url = assetUrl(plugin, entry);
    const source = await (loader.fetchSource ?? defaultFetchSource)(url);
    const blob = new Blob([source], {type: "text/javascript"});
    const blobUrl = URL.createObjectURL(blob);
    let module: unknown;
    try {
      module = await (loader.importModule ?? defaultImportModule)(blobUrl);
    } finally {
      URL.revokeObjectURL(blobUrl);
    }
    applyModule(plugin, version, module);
  })();

  inFlight.set(cacheKey, task);
  return task;
}

/** 侧栏应用模块默认导出的 React 组件收到的宿主能力。 */
export interface PluginAppHostProps {
  plugin: string;
  app: string;
  version: string;
  apiBase: string;
  React: typeof React;
  ReactDOM: typeof ReactDOM;
  jsx: typeof jsx;
  jsxs: typeof jsxs;
  Fragment: typeof Fragment;
  request: typeof request;
}

export type PluginAppComponent = React.ComponentType<PluginAppHostProps>;

const appModules = new Map<string, Promise<PluginAppComponent>>();

/**
 * 加载一个插件侧栏应用的 ESM 组件。
 * 入口必须是平台托管的同源路径（后端已经校验过 ui/ 子树与大小）；
 * 这里再拒绝绝对 URL、其它域名和路径穿越，避免绕过静态资源边界。
 */
export function loadPluginApp(plugin: string, appId: string, entryUrl: string): Promise<PluginAppComponent> {
  const key = keyOf(plugin, appId);
  const existing = appModules.get(key);
  if (existing) return existing;
  const task = (async () => {
    if (
      !entryUrl.startsWith("/tools/plugins/") ||
      entryUrl.includes("://") ||
      entryUrl.split("/").includes("..")
    ) {
      throw new Error("插件应用入口不在允许的同源路径内");
    }
    installGlobals();
    const url = `${getApiBase().replace(/\/$/, "")}${entryUrl}`;
    const source = await (loader.fetchSource ?? defaultFetchSource)(url);
    const blob = new Blob([source], {type: "text/javascript"});
    const blobUrl = URL.createObjectURL(blob);
    let module: unknown;
    try {
      module = await (loader.importModule ?? defaultImportModule)(blobUrl);
    } finally {
      URL.revokeObjectURL(blobUrl);
    }
    const candidate = module as {default?: unknown; App?: unknown};
    const component = candidate?.default ?? candidate?.App;
    if (typeof component !== "function") {
      throw new Error(`${plugin}:${appId} 的应用入口必须默认导出 React 组件`);
    }
    return component as PluginAppComponent;
  })();
  appModules.set(key, task);
  void task.catch(() => {
    appModules.delete(key);
  });
  return task;
}

/** 测试用：清空侧栏应用模块缓存。 */
export function __resetPluginAppCache(): void {
  appModules.clear();
}

function applyModule(plugin: string, version: string, module: unknown): void {
  const host: PluginUiHost = {
    plugin,
    version,
    React,
    ReactDOM,
    jsx,
    jsxs,
    Fragment,
    registerRenderer: (name, component) => registerPluginRenderer(plugin, name, component),
  };

  const candidate = module as {default?: unknown; renderers?: unknown};
  if (typeof candidate?.default === "function") {
    (candidate.default as (host: PluginUiHost) => void)(host);
    return;
  }
  if (candidate?.renderers && typeof candidate.renderers === "object") {
    for (const [name, component] of Object.entries(candidate.renderers as Record<string, unknown>)) {
      if (typeof component === "function") {
        registerPluginRenderer(plugin, name, component as PluginRenderer);
      }
    }
    return;
  }
  throw new Error(`${plugin} 的界面模块必须默认导出 setup(host) 或导出 renderers 对象`);
}

// ---------------------------------------------------------------------------
// 插件目录：工具结果只有工具名，渲染前要知道这个工具属于哪个插件、有没有界面
// ---------------------------------------------------------------------------

interface UiMeta {
  entry: string;
  version: string;
}

let catalog: Map<string, UiMeta> | null = null;
let catalogTask: Promise<Map<string, UiMeta>> | null = null;

function loadCatalog(): Promise<Map<string, UiMeta>> {
  if (catalog) return Promise.resolve(catalog);
  if (catalogTask) return catalogTask;
  catalogTask = api
    .plugins()
    .then((plugins) => {
      const map = new Map<string, UiMeta>();
      for (const plugin of plugins) {
        const entry = plugin.ui?.entry ?? "";
        if (entry) map.set(plugin.name, {entry, version: plugin.version});
      }
      catalog = map;
      return map;
    })
    .catch(() => new Map<string, UiMeta>());
  return catalogTask;
}

/** 测试用：重置目录缓存。 */
export function __resetPluginUiCatalog(): void {
  catalog = null;
  catalogTask = null;
}

/**
 * 某个工具背后的插件界面元数据。拿不到（不是插件、没有界面、目录接口挂了）
 * 就是 undefined——调用方据此退回内置渲染器。
 */
export function usePluginUiMeta(tool: string): UiMeta | undefined {
  const [meta, setMeta] = React.useState<UiMeta | undefined>(() => catalog?.get(tool));
  React.useEffect(() => {
    let alive = true;
    void loadCatalog().then((map) => {
      if (alive) setMeta(map.get(tool));
    });
    return () => {
      alive = false;
    };
  }, [tool]);
  return meta;
}

/** 取（必要时加载）某个插件注册的渲染器；没有就返回 undefined。 */
export function usePluginRenderer(
  tool: string,
  meta: UiMeta | undefined,
  name: string | undefined,
): PluginRenderer | undefined {
  const [tick, bump] = React.useReducer((value: number) => value + 1, 0);
  React.useEffect(() => subscribePluginUi(bump), []);

  React.useEffect(() => {
    if (!meta || !name) return;
    void loadPluginUi(tool, meta.entry, meta.version).catch((error: unknown) => {
      // 加载失败是「这个插件没有界面」，不是「这条对话出错」：
      // 记一笔就退回内置渲染器，让用户至少还能看到 JSON。
      console.warn(`[plugin-ui] ${tool} 加载失败`, error);
    });
  }, [tool, meta, name]);

  // tick 只是为了让注册表变化触发重渲染
  void tick;
  return getPluginRenderer(tool, name);
}
