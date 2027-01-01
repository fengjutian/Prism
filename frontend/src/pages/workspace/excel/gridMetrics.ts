import type {Matrix} from "./gridAnalysis";
import {columnLabel} from "./sheetCoordinates";
import type {Engine} from "./gridEngine";

type Value = Matrix[number][number];
type Metric = {count: number; sum: number; min: number; max: number};
type Options = {row: number; column: number; value: number; filter: number; match: string; operation: string};
function measure() {
  return {count: 0, sum: 0, min: Infinity, max: -Infinity};
}
function include(m: Metric, n: number) {
  m.count++;
  m.sum += n;
  m.min = Math.min(m.min, n);
  m.max = Math.max(m.max, n);
}
function result(m: Metric | undefined, op: string) {
  if (!m?.count) return null;
  switch (op) {
    case "avg":
      return m.sum / m.count;
    case "count":
      return m.count;
    case "min":
      return m.min;
    case "max":
      return m.max;
    default:
      return m.sum;
  }
}
export function crossTable(rows: Matrix, options: Options, totalLabel: string) {
  const {row, column, value, filter, match, operation} = options;
  const groups = new Map<Value, {overall: Metric; parts: Map<Value, Metric>}>();
  const columns = new Map<Value, Metric>();
  const overall = measure();
  const query = match.trim().toLowerCase();
  const records: Matrix = [];
  for (let i = 1; i < rows.length; i++) {
    const record = rows[i];
    if (
      query &&
      !String(record[filter] ?? "")
        .toLowerCase()
        .includes(query)
    )
      continue;
    const raw = record[value];
    if (raw == null || String(raw).trim() === "") continue;
    const number = operation === "count" ? 1 : Number(raw);
    if (!Number.isFinite(number) || (operation !== "count" && typeof raw === "boolean")) continue;
    records.push(record);
    const key = record[row];
    const group = groups.get(key) ?? {overall: measure(), parts: new Map<Value, Metric>()};
    groups.set(key, group);
    include(group.overall, number);
    include(overall, number);
    if (column >= 0) {
      const label = record[column];
      const part = group.parts.get(label) ?? measure();
      const subtotal = columns.get(label) ?? measure();
      include(part, number);
      include(subtotal, number);
      group.parts.set(label, part);
      columns.set(label, subtotal);
    }
    if ((groups.size + 2) * (columns.size + 2) > 50000 || columns.size > 200) throw Error();
  }
  const labels = Array.from(columns.keys());
  const table: Matrix = [[rows[0][row], ...labels, totalLabel]];
  const chart: Matrix = [[rows[0][row], rows[0][value]]];
  for (const [key, group] of groups) {
    const metric = result(group.overall, operation);
    table.push([key, ...labels.map((label) => result(group.parts.get(label), operation)), metric]);
    chart.push([key, metric]);
  }
  const total = result(overall, operation);
  table.push([totalLabel, ...Array.from(columns.values(), (item) => result(item, operation)), total]);
  return {table, chart, total, count: overall.count, records};
}

const fixes: Record<string, string> = {
  SUMM: "SUM",
  AVEREGE: "AVERAGE",
  AVARAGE: "AVERAGE",
  COUNTT: "COUNT",
  MNI: "MIN",
  MAXX: "MAX",
};
export function formulaIssue(formula: string, value: Value) {
  if (!formula) return;
  const typo =
    /^=(SUMM|AVEREGE|AVARAGE|COUNTT|MNI|MAXX)\(\s*\$?[A-Z]{1,3}\$?[1-9]\d{0,6}(?:\s*:\s*\$?[A-Z]{1,3}\$?[1-9]\d{0,6})?\s*\)$/i.exec(
      formula,
    );
  if (typo && value === "#NAME?")
    return {error: value, repair: `=${fixes[typo[1].toUpperCase()]}${formula.slice(typo[1].length + 1)}`};
  if (
    typeof value === "string" &&
    /^#(?:DIV\/0!|N\/A|VALUE!|REF!|NAME\?|NUM!|NULL!|SPILL!|CALC!|CYCLE!|ERROR!)$/.test(value)
  )
    return {error: value};
  if (formula.replace(/"(?:[^"]|"")*"/g, "").includes("#REF!")) return {error: "#REF!"};
}
type Book = Engine["book"];
export type Source = {id: string; name: string; address: string};
export function pinSelection(book: Book): Source {
  const sheet = book.getActiveSheet();
  const selection = book.getActiveRange();
  const range =
    !selection || selection.getHeight() * selection.getWidth() === 1 ? sheet.getDataRange() : selection;
  if (range.getHeight() * range.getWidth() > 50000) throw Error();
  return {id: sheet.getSheetId(), name: sheet.getSheetName(), address: range.getA1Notation()};
}
export function readSource(book: Book, source: Source, diagnose: boolean) {
  const sheet = book.getSheetBySheetId(source.id);
  if (!sheet || sheet.getSheetName() !== source.name) throw Error();
  const range = sheet.getRange(source.address);
  if (range.getHeight() * range.getWidth() > 50000) throw Error();
  const rows = range.getValues().map((row) => row.map((v) => v ?? null));
  const issues: {address: string; formula: string; error: string; repair?: string}[] = [];
  if (diagnose) {
    range.getFormulas().forEach((line, r) => {
      line.forEach((formula, c) => {
        const issue = formulaIssue(formula, rows[r][c]);
        if (issue)
          issues.push({
            ...issue,
            formula,
            address: columnLabel(range.getColumn() + c) + (range.getRow() + r + 1),
          });
      });
    });
  }
  return {rows, issues};
}
export function repairFormula(
  book: Book,
  source: Source,
  issue: {address: string; formula: string; repair?: string},
) {
  const sheet = book.getActiveSheet();
  if (sheet.getSheetId() !== source.id || sheet.getSheetName() !== source.name) throw Error();
  const target = sheet.getRange(issue.address);
  const formula = target.getFormula();
  if (
    !issue.repair ||
    target.isPartOfMerge() ||
    formula !== issue.formula ||
    formulaIssue(formula, target.getValue())?.repair !== issue.repair
  )
    throw Error();
  target.setFormula(issue.repair);
}
