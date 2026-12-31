import {openGrid} from "./gridIO";
import type {Matrix} from "./gridAnalysis";

// Merge only cached values. Never evaluate external formulas when consolidating files.
export async function combineBooks(files: File[]): Promise<Matrix> {
  if (!files.length || files.length > 20) throw Error();
  const output: Matrix = [];
  let width = 0;
  for (const file of files) {
    const data = await openGrid(file);
    const sheet = data.sheets?.[data.sheetOrder?.[0] ?? ""];
    if (!sheet || sheet.hidden || !sheet.cellData?.[0]) throw Error();
    const header = sheet.cellData[0];
    const size = 1 + Math.max(...Object.keys(header).map(Number));
    if (!size || size > 1000 || (width && width !== size)) throw Error();
    width = size;
    for (const [index, row] of Object.entries(sheet.cellData)) {
      if (!row) continue;
      if (Object.keys(row).some((c) => Number(c) >= width)) throw Error();
      const values = Array.from({length: width}, (_, i) => {
        const item = row[i];
        if (item?.f && item.v == null) throw Error();
        return item?.v ?? null;
      });
      if (index === "0" && output.length) {
        if (JSON.stringify(values) !== JSON.stringify(output[0])) throw Error();
        continue;
      }
      output.push(values);
      if (output.length * width > 50000) throw Error();
    }
  }
  return output;
}
