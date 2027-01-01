import ExcelJS from "exceljs";
import {unzipSync, zipSync, strFromU8, strToU8} from "fflate";
import type {Matrix} from "./gridAnalysis";
import {columnLabel} from "./sheetCoordinates";

export type PivotJob = {
  kind: "pivot";
  headers: Matrix[number];
  records: Matrix;
  table: Matrix;
  row: number;
  column: number;
  value: number;
  operation: string;
  caption: string;
  dataSheet: string;
  pivotSheet: string;
};
const ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main";
const rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships";
const decl = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>';
function attr(text: string) {
  return text
    .replace(/_x[0-9a-f]{4}_/gi, (m) => `_x005F_${m.slice(1)}`)
    .replace(/\p{Cc}/gu, (c) => (c.charCodeAt(0) >= 32 || "\t\n\r".includes(c) ? c : ""))
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("\n", "&#10;")
    .replaceAll("\r", "&#13;")
    .replaceAll("\t", "&#9;");
}
function relationship(type: string, target: string) {
  return `<Relationship Id="rIdPivot" Type="${rel}/${type}" Target="${target}"/>`;
}
function relationships(type: string, target: string) {
  return `<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">${relationship(type, target)}</Relationships>`;
}
function axis(name: string, field: number, size: number) {
  if (field < 0) return '<colItems count="1"><i><x/></i></colItems>';
  return `<${name}Fields count="1"><field x="${field}"/></${name}Fields><${name}Items count="${size + 1}">${Array.from({length: size}, (_, i) => `<i><x v="${i}"/></i>`).join("")}<i t="grand"><x/></i></${name}Items>`;
}
type Value = Matrix[number][number];
function dictionary(values: Value[]) {
  const numbers = values.filter((v): v is number => typeof v === "number");
  const limits = numbers.length
    ? ` minValue="${Math.min(...numbers)}" maxValue="${Math.max(...numbers)}" containsInteger="${+numbers.every(Number.isInteger)}"`
    : "";
  const kinds = new Set(values.filter((v) => v != null).map((v) => typeof v));
  const items = values.map((v) =>
    v == null
      ? "<m/>"
      : typeof v === "number"
        ? `<n v="${v}"/>`
        : typeof v === "boolean"
          ? `<b v="${Number(v)}"/>`
          : `<s v="${attr(v)}"/>`,
  );
  return `<sharedItems${limits} count="${items.length}" containsBlank="${+values.includes(null)}" containsNumber="${+kinds.has("number")}" containsString="${+(kinds.has("string") || kinds.has("boolean"))}" containsMixedTypes="${+(kinds.size > 1)}" containsSemiMixedTypes="${+(kinds.size !== 1 || !kinds.has("number"))}">${items.join("")}</sharedItems>`;
}
export async function pivotFile(job: PivotJob) {
  const {records, row, column, value, operation, table, dataSheet, pivotSheet} = job;
  const subtotal = operation === "avg" ? "average" : operation;
  if (!["sum", "count", "average", "min", "max"].includes(subtotal) || !records.length || row === column)
    throw Error();
  const used = new Set<string>();
  function unique(label: string) {
    const base = label.slice(0, 240);
    let name = base;
    for (let n = 2; used.has(name.toLowerCase()); n++) name = `${base} ${n}`;
    used.add(name.toLowerCase());
    return name;
  }
  const headers = job.headers.map((v, i) => unique(String(v ?? "").trim() || columnLabel(i)));
  const caption = unique(`${job.caption} · ${headers[value]}`);
  const indexed = headers.map(() => new Map<Value, number>());
  const rows = records.map((record) =>
    record.map((v, i) => {
      const val = i === value && operation !== "count" ? Number(v) : v;
      const map = indexed[i];
      if (!map.has(val)) map.set(val, map.size);
      return val;
    }),
  );
  const book = new ExcelJS.Workbook();
  const pivot = book.addWorksheet(pivotSheet);
  const source = book.addWorksheet(dataSheet);
  source.addRows([headers, ...rows]);
  source.autoFilter = {from: "A1", to: columnLabel(headers.length - 1) + (rows.length + 1)};
  const hasColumns = column >= 0;
  if (hasColumns) pivot.addRow([caption, headers[column]]);
  pivot.addRows(table);
  if (!hasColumns) pivot.getCell("B1").value = caption;
  for (const sheet of [source, pivot]) {
    sheet.views = [{state: "frozen", ySplit: sheet === pivot && hasColumns ? 2 : 1}];
    sheet.columns.forEach((col) => {
      col.width = 19;
    });
    sheet.getRow(1).font = {bold: true, color: {argb: "FF087D70"}};
  }
  const files = unzipSync(new Uint8Array(await book.xlsx.writeBuffer()));
  function add(path: string, xml: string) {
    files[`xl/${path}`] = strToU8(decl + xml);
  }
  function append(path: string, end: string, content: string) {
    const xml = strFromU8(files[path]);
    if (!xml.includes(end)) throw Error();
    files[path] = strToU8(xml.replace(end, () => content + end));
  }
  const definition = "pivotCache/pivotCacheDefinition1.xml";
  const cache = "pivotCache/pivotCacheRecords1.xml";
  const report = "pivotTables/pivotTable1.xml";
  append(
    "[Content_Types].xml",
    "</Types>",
    [
      [definition, "pivotCacheDefinition"],
      [cache, "pivotCacheRecords"],
      [report, "pivotTable"],
    ]
      .map(
        ([path, type]) =>
          `<Override PartName="/xl/${path}" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.${type}+xml"/>`,
      )
      .join(""),
  );
  append("xl/_rels/workbook.xml.rels", "</Relationships>", relationship("pivotCacheDefinition", definition));
  append(
    "xl/workbook.xml",
    "</workbook>",
    '<pivotCaches><pivotCache cacheId="1" r:id="rIdPivot"/></pivotCaches>',
  );
  add("worksheets/_rels/sheet1.xml.rels", relationships("pivotTable", `../${report}`));
  add("pivotTables/_rels/pivotTable1.xml.rels", relationships("pivotCacheDefinition", `../${definition}`));
  add(
    "pivotCache/_rels/pivotCacheDefinition1.xml.rels",
    relationships("pivotCacheRecords", "pivotCacheRecords1.xml"),
  );
  const fields = headers
    .map(
      (header, i) => `<cacheField name="${attr(header)}">${dictionary([...indexed[i].keys()])}</cacheField>`,
    )
    .join("");
  add(
    definition,
    `<pivotCacheDefinition xmlns="${ns}" xmlns:r="${rel}" r:id="rIdPivot" refreshOnLoad="1" createdVersion="6" refreshedVersion="6" minRefreshableVersion="3" recordCount="${rows.length}"><cacheSource type="worksheet"><worksheetSource ref="A1:${columnLabel(headers.length - 1)}${rows.length + 1}" sheet="${attr(dataSheet)}"/></cacheSource><cacheFields count="${headers.length}">${fields}</cacheFields></pivotCacheDefinition>`,
  );
  add(
    cache,
    `<pivotCacheRecords xmlns="${ns}" count="${rows.length}">${rows.map((record) => `<r>${record.map((v, i) => `<x v="${indexed[i].get(v)}"/>`).join("")}</r>`).join("")}</pivotCacheRecords>`,
  );
  const pivotFields = indexed
    .map((map, i) => {
      const axisName = i === row ? "axisRow" : i === column ? "axisCol" : null;
      const data = i === value ? ' dataField="1"' : "";
      if (!axisName) return `<pivotField showAll="0"${data}/>`;
      return `<pivotField axis="${axisName}" showAll="0"${data}><items count="${map.size + 1}">${Array.from(map.values(), (n) => `<item x="${n}"/>`).join("")}<item t="default"/></items></pivotField>`;
    })
    .join("");
  add(
    report,
    `<pivotTableDefinition xmlns="${ns}" name="PrismPivot" cacheId="1" dataCaption="Values" updatedVersion="6" createdVersion="6" minRefreshableVersion="3" useAutoFormatting="1"><location ref="A1:${columnLabel(table[0].length - 1)}${table.length + Number(hasColumns)}" firstHeaderRow="1" firstDataRow="${hasColumns ? 2 : 1}" firstDataCol="1"/><pivotFields count="${headers.length}">${pivotFields}</pivotFields>${axis("row", row, indexed[row].size)}${axis("col", column, indexed[column]?.size ?? 0)}<dataFields count="1"><dataField name="${attr(caption)}" fld="${value}" subtotal="${subtotal}"/></dataFields><pivotTableStyleInfo name="PivotStyleLight16" showRowHeaders="1" showColHeaders="1" showLastColumn="1"/></pivotTableDefinition>`,
  );
  return new File([new Uint8Array(zipSync(files, {level: 3}))], `${pivotSheet}.xlsx`, {
    type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
  });
}
