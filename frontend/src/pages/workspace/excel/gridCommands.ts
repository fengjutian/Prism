import {analyzeGrid, type Matrix} from "./gridAnalysis";
const operations = [
  [/去重|deduplicat|remove duplicates/i, "unique"],
  [/脱敏|mask/i, "mask"],
  [/向下填充|fill down/i, "fill"],
  [/空格|trim/i, "trim"],
  [/汇总|group by/i, "pivot"],
  [/质量|quality/i, "quality"],
  [/预测|forecast/i, "forecast"],
  [/异常|outlier/i, "anomaly"],
  [/相关|correlation/i, "correlation"],
] as const;
export function commandPreview(input: string, rows: Matrix, key: number, value: number) {
  const matches = operations.filter(([pattern]) => pattern.test(input));
  if (matches.length !== 1) throw Error();
  const mode = matches[0][1];
  const selected = input.match(/(?:第|column)\s*(\d+)\s*(?:列)?/i);
  const index = selected ? Number(selected[1]) - 1 : key;
  const output = analyzeGrid(
    rows,
    mode,
    index,
    value,
    [],
    /平均|average/i.test(input) ? "avg" : /计数|count/i.test(input) ? "count" : "sum",
  );
  const diff = ["trim", "mask", "unique", "fill"].includes(mode)
    ? analyzeGrid(rows, "diff", 0, 0, output)
    : undefined;
  return {output, diff};
}
