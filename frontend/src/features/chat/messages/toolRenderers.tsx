import {Descriptions, Table, Typography} from "../../../shared/ui/kit";
import type {TableColumnsType} from "../../../shared/ui/kit";
import type {JSX} from "react";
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
}

/**
 * 工具结果的展示宿主。
 *
 * 三条优先级：
 *
 * 1. **插件自带前端**：插件清单声明了 `ui.entry` 且模块里注册了这个渲染器名
 *    → 用插件自己的组件画。它抛错时由 error boundary 退回 JSON。
 * 2. **内置渲染器**：json / table / keyvalue / text。
 * 3. **退回 JSON**：名字认不出、载荷形状对不上，都以 JSON 收场——
 *    任何情况下都不解析 HTML，工具返回值只能当纯文本显示。
 */
export function ToolResultView({tool, status, result, renderer}: ToolResultViewProps): JSX.Element {
  const {t} = usePreferences();
  const meta = usePluginUiMeta(tool);
  const PluginView = usePluginRenderer(tool, meta, renderer);
  const name = resolveToolRenderer(renderer);
  const failed = status === "failed" || status === "denied";

  if (PluginView) {
    return (
      <div className="tool-result">
        {failed && (
          <Typography.Text type="danger">{t("工具 {0} 执行未成功（{1}）", tool, status)}</Typography.Text>
        )}
        <PluginUiBoundary fallback={<JsonView result={result} />}>
          <PluginView result={result} tool={tool} status={status} />
        </PluginUiBoundary>
      </div>
    );
  }

  return (
    <div className="tool-result">
      {failed && (
        <Typography.Text type="danger">{t("工具 {0} 执行未成功（{1}）", tool, status)}</Typography.Text>
      )}
      {name === "json" && <JsonView result={result} />}
      {name === "text" && <TextView result={result} />}
      {name === "table" && <TableView result={result} />}
      {name === "keyvalue" && <KeyValueView result={result} />}
    </div>
  );
}
