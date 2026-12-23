import {Button, Descriptions, Inline, Table, Tag, Text} from "@prism/ui";
import type {TableColumnsType} from "@prism/ui";
import type {JSX} from "react";
import {useEffect, useState} from "react";
import {downloadArtifact, fetchArtifactBlob} from "../../../api";
import {usePreferences} from "../../../preferences/Preferences";
import {PluginUiBoundary} from "./PluginUiBoundary";
import {usePluginRenderer, usePluginUiMeta} from "./pluginUi";

export type ToolRendererName = "json" | "table" | "keyvalue" | "text";

/** 与后端插件清单的白名单保持一致：json / table / keyvalue / text。 */
const RENDERER_NAMES: ToolRendererName[] = ["json", "table", "keyvalue", "text"];

export const DEFAULT_TOOL_RENDERER: ToolRendererName = "json";

/**
 * 把插件声明的渲染器名收敛成前端认识的那几种。
 * 后端已经按白名单过滤过一遍，前端再兜一层：认不出的名字一律退回 json，
 * 免得一个错名字让整块结果渲染不出来。
 */
export function resolveToolRenderer(name?: string): ToolRendererName {
  return RENDERER_NAMES.find((item) => item === name) ?? DEFAULT_TOOL_RENDERER;
}

function parseJsonObject(result: unknown): Record<string, unknown> | null {
  if (isPlainObject(result)) return result;
  if (typeof result !== "string") return null;
  try {
    const parsed = JSON.parse(result) as unknown;
    return isPlainObject(parsed) ? parsed : null;
  } catch {
    return null;
  }
}

/** 读取 Octop 插件包络里的渲染器名。 */
export function octopUiRenderer(result: unknown): string | undefined {
  const payload = parseJsonObject(result);
  const hint = payload?.octop_ui;
  if (!isPlainObject(hint) || typeof hint.renderer !== "string") return undefined;
  const renderer = hint.renderer.trim();
  return renderer || undefined;
}

/** 渲染前解包 Octop 插件的 `octop_ui` 包络，与上游 `data` 语义对齐。 */
export function unwrapOctopUi(result: unknown): unknown {
  const payload = parseJsonObject(result);
  if (!payload || !octopUiRenderer(payload)) return result;
  if ("data" in payload) return payload.data;
  return result;
}

/** 普通对象判定：数组、null、Date 之类都不算「键值对」。 */
function isPlainObject(value: unknown): value is Record<string, unknown> {
  if (typeof value !== "object" || value === null) return false;
  const proto = Object.getPrototypeOf(value);
  return proto === Object.prototype || proto === null;
}

/** 单元格取值：只认字符串和数字，其余退化成文本，别在单元格里塞原始对象。 */
function cellText(value: unknown): string {
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  if (value === null || value === undefined) return "";
  try {
    return JSON.stringify(value) ?? String(value);
  } catch {
    return String(value);
  }
}

/**
 * JSON 兜底视图。
 * JSON.stringify 可能抛（循环引用）也可能返回 undefined，
 * 所以这里自己兜一层：展示层不该把整块结果搞崩。
 */
function JsonView({result}: {result: unknown}) {
  const {t} = usePreferences();
  if (result === null || result === undefined) return <pre className="tool-result-json">{t("(无结果)")}</pre>;
  let text: string;
  try {
    text = JSON.stringify(result, null, 2) ?? String(result);
  } catch {
    text = String(result);
  }
  return <pre className="tool-result-json">{text}</pre>;
}

/**
 * 纯文本视图：字符串直接显示，对象取 text 字段，其余退回 json。
 * 用 pre-wrap 保留换行——工具输出通常带缩进和空行。
 */
function TextView({result}: {result: unknown}) {
  const style = {whiteSpace: "pre-wrap" as const};
  if (typeof result === "string")
    return (
      <pre className="tool-result-text" style={style}>
        {result}
      </pre>
    );
  if (isPlainObject(result) && typeof result.text === "string") {
    return (
      <pre className="tool-result-text" style={style}>
        {result.text}
      </pre>
    );
  }
  return <JsonView result={result} />;
}

interface TableShape {
  columns: string[];
  rows: string[][];
}

/**
 * 识别表格载荷：{ columns: string[], rows: (string|number)[][] }。
 * 形状不完全对就返回 null 让调用方退回 json——
 * 插件写错形状时，看到原始 JSON 比我替它猜一个表格更有用。
 */
function readTableShape(result: unknown): TableShape | null {
  if (!isPlainObject(result)) return null;
  const {columns, rows} = result;
  if (!Array.isArray(columns) || !columns.length) return null;
  if (!Array.isArray(rows)) return null;
  const names = columns.map((item) => String(item));
  const body: string[][] = [];
  for (const row of rows) {
    if (!Array.isArray(row)) return null;
    body.push(row.map((item) => cellText(item)));
  }
  return {columns: names, rows: body};
}

/** 表格视图：形状对得上用项目自己的 Table，对不上退回 json。 */
function TableView({result}: {result: unknown}) {
  const shape = readTableShape(result);
  if (!shape) return <JsonView result={result} />;
  const columns: TableColumnsType<Record<string, string>> = shape.columns.map((title, index) => ({
    title,
    key: `col-${index}`,
    dataIndex: String(index),
  }));
  const dataSource = shape.rows.map((row, index) => {
    const record: Record<string, string> = {key: `row-${index}`};
    row.forEach((cell, cellIndex) => {
      record[String(cellIndex)] = cell;
    });
    return record;
  });
  return <Table size="small" pagination={false} rowKey="key" columns={columns} dataSource={dataSource} />;
}

/** 键值表视图：普通对象用项目自己的 Descriptions，数组等退回 json。 */
function KeyValueView({result}: {result: unknown}) {
  if (!isPlainObject(result)) return <JsonView result={result} />;
  const entries = Object.entries(result);
  if (!entries.length) return <JsonView result={result} />;
  const items = entries.map(([key, value]) => ({key, label: key, children: <span>{cellText(value)}</span>}));
  return <Descriptions size="small" column={1} bordered items={items} />;
}

export interface ToolResultViewProps {
  tool: string;
  status: string;
  result: unknown;
  renderer?: string;
  errorCode?: string;
  errorMessage?: string;
}

const TODO_STATUS_LABEL: Record<string, string> = {
  pending: "待办",
  in_progress: "进行中",
  completed: "已完成",
};

const TODO_STATUS_MARK: Record<string, string> = {
  pending: "○",
  in_progress: "▸",
  completed: "✓",
};

/**
 * 识别 `write_todos` 的载荷：{ todos: [{content, status}] }。
 * 形状不对返回 null，退回 JSON——猜一个清单比显示原始 JSON 更糟。
 */
export function readTodos(result: unknown): {content: string; status: string}[] | null {
  if (!isPlainObject(result) || !Array.isArray(result.todos)) return null;
  const todos: {content: string; status: string}[] = [];
  for (const item of result.todos) {
    if (!isPlainObject(item) || typeof item.content !== "string") return null;
    todos.push({content: item.content, status: String(item.status ?? "pending")});
  }
  return todos;
}

/**
 * 待办清单视图。
 *
 * 为什么值得单独画：模型自己写的计划原本埋在 JSON 里，用户只能看到一团文本；
 * 画成勾选清单之后，「做到哪一步了」一眼可见——这也是这个工具存在的意义。
 */
export function TodosView({
  result,
  renderDetails,
}: {
  result: unknown;
  renderDetails?: (key: string) => JSX.Element | null;
}) {
  const {t} = usePreferences();
  const todos = readTodos(result);
  if (!todos) return <JsonView result={result} />;
  const done = todos.filter((item) => item.status === "completed").length;
  // 同一条内容可能出现多次（模型经常先写两条一样的），用出现序号做 key，
  // 不用数组下标：下标在重排时会让 React 复用错节点。
  const seen = new Map<string, number>();
  const rows = todos.map((item) => {
    const occurrence = (seen.get(item.content) ?? 0) + 1;
    seen.set(item.content, occurrence);
    return {...item, key: `${item.content}#${occurrence}`};
  });
  return (
    <div className="tool-todos">
      <div className="tool-todos-head">
        <Text strong>{t("待办清单")}</Text>
        <Text type="secondary">{t("{0}/{1} 已完成", String(done), String(todos.length))}</Text>
      </div>
      <ul className="tool-todos-list">
        {rows.map((item) => (
          <li className={`tool-todo tool-todo-${item.status}`} key={item.key}>
            <span aria-hidden className="tool-todo-mark">
              {TODO_STATUS_MARK[item.status] ?? "○"}
            </span>
            <span className="tool-todo-text">{item.content}</span>
            <span className="tool-todo-status">{t(TODO_STATUS_LABEL[item.status] ?? "待办")}</span>
            {renderDetails?.(item.key)}
          </li>
        ))}
      </ul>
    </div>
  );
}

function formatSize(value: unknown): string {
  if (typeof value !== "number" || value <= 0) return "";
  if (value < 1024) return `${value} B`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`;
  return `${(value / (1024 * 1024)).toFixed(1)} MB`;
}

/**
 * 交付卡片：`send_file_to_user` 的返回值。
 *
 * 下载走 `downloadArtifact`（带鉴权头的 blob 下载），**不能用裸 `<a href>`**：
 * 下载接口要 Authorization，直接点链接只会得到 401。
 */
function DeliveryView({result}: {result: unknown}) {
  const {t} = usePreferences();
  const artifactId =
    isPlainObject(result) && typeof result.artifact_id === "string" ? result.artifact_id : "";
  const kind = isPlainObject(result) && typeof result.type === "string" ? result.type : "file";
  const [mediaUrl, setMediaUrl] = useState("");
  useEffect(() => {
    if (!artifactId || (kind !== "image" && kind !== "video")) {
      setMediaUrl("");
      return;
    }
    let active = true;
    let objectUrl = "";
    setMediaUrl("");
    void fetchArtifactBlob(artifactId)
      .then((blob) => {
        if (!active) return;
        objectUrl = URL.createObjectURL(blob);
        setMediaUrl(objectUrl);
      })
      .catch(() => {
        if (active) setMediaUrl("");
      });
    return () => {
      active = false;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [artifactId, kind]);

  if (!isPlainObject(result) || typeof result.filename !== "string") {
    return <JsonView result={result} />;
  }
  const note = typeof result.note === "string" ? result.note : "";
  const size = formatSize(result.size);
  return (
    <div className="tool-delivery">
      <Inline size={8} wrap>
        <Tag>{String(result.type ?? "file")}</Tag>
        <Text strong>{result.filename}</Text>
        {size && <Text type="secondary">{size}</Text>}
      </Inline>
      {mediaUrl && kind === "image" && (
        <img className="tool-delivery-media" src={mediaUrl} alt={String(result.filename)} />
      )}
      {mediaUrl && kind === "video" && (
        // biome-ignore lint/a11y/useMediaCaption: delivered videos do not always include a caption artifact.
        <video className="tool-delivery-media" src={mediaUrl} controls preload="metadata" />
      )}
      {note && (
        <Text as="p" type="secondary">
          {note}
        </Text>
      )}
      {artifactId && (
        <Button size="small" onClick={() => void downloadArtifact(artifactId, result.filename as string)}>
          {t("下载文件")}
        </Button>
      )}
    </div>
  );
}

/**
 * 核心工具自带视图：按**工具名**匹配，优先于插件渲染器与通用渲染器。
 * 只放平台内建工具；插件仍然走自己的 `ui.entry`。
 */
const CORE_RENDERERS: Record<string, (result: unknown) => JSX.Element | null> = {
  write_todos: (result) => <TodosView result={result} />,
  send_file_to_user: (result) => <DeliveryView result={result} />,
};

/**
 * 工具结果的展示宿主。
 *
 * 三条优先级：
 *
 * 1. **插件自带前端**：插件清单声明了 `ui.entry` 且模块里注册了渲染器
 *    → 用插件自己的组件画。`renderer` 缺失时按工具名兜底（自带前端的插件
 *    在工具结果里没有 renderer 名，约定渲染器名等于插件名）。它抛错时由
 *    error boundary 退回 JSON。
 * 2. **内置渲染器**：json / table / keyvalue / text。
 * 3. **退回 JSON**：名字认不出、载荷形状对不上，都以 JSON 收场——
 *    任何情况下都不解析 HTML，工具返回值只能当纯文本显示。
 */
export function ToolResultView({
  tool,
  status,
  result,
  renderer,
  errorCode,
  errorMessage,
}: ToolResultViewProps): JSX.Element {
  const {t} = usePreferences();
  const meta = usePluginUiMeta(tool);
  const effectiveRenderer = renderer || octopUiRenderer(result);
  const pluginResult = unwrapOctopUi(result);
  // 自带前端的插件注册时只存 ui_entry、不存 renderer，结果里的 renderer 是空串。
  // 约定渲染器名 = 插件名（= 工具名），所以这里用 tool 兜底；
  // 插件没注册同名渲染器时仍然拿不到组件，退回内置渲染器，行为不变。
  const PluginView = usePluginRenderer(tool, meta, effectiveRenderer || tool);
  const name = resolveToolRenderer(effectiveRenderer);
  const failed = status === "failed" || status === "denied";
  const core = CORE_RENDERERS[tool];
  const failure = failed ? (
    <div>
      <Text type="danger">{t("工具 {0} 执行未成功（{1}）", tool, status)}</Text>
      {(errorCode || errorMessage) && (
        <Text type="danger">{[errorCode, errorMessage].filter(Boolean).join("：")}</Text>
      )}
    </div>
  ) : null;

  if (core) {
    return (
      <div className="tool-result">
        {failure}
        {core(result)}
      </div>
    );
  }

  if (PluginView) {
    return (
      <div className="tool-result">
        {failure}
        <PluginUiBoundary fallback={<JsonView result={result} />}>
          <PluginView result={pluginResult} tool={tool} status={status} />
        </PluginUiBoundary>
      </div>
    );
  }

  return (
    <div className="tool-result">
      {failure}
      {name === "json" && <JsonView result={result} />}
      {name === "text" && <TextView result={result} />}
      {name === "table" && <TableView result={result} />}
      {name === "keyvalue" && <KeyValueView result={result} />}
    </div>
  );
}
