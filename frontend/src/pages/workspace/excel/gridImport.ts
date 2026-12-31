import type {Matrix} from "./gridAnalysis";
export async function queryLocal(file: File, sql: string) {
  if (file.size > 24 * 1024 * 1024) throw Error();
  const bytes = await file.arrayBuffer();
  const worker = new Worker(new URL("./gridSql.worker.ts", import.meta.url), {type: "module"});
  return new Promise<Matrix>((resolve, reject) => {
    const timer = setTimeout(() => {
      worker.terminate();
      reject(Error());
    }, 15000);
    worker.onmessage = ({data}) => {
      clearTimeout(timer);
      worker.terminate();
      if (data) resolve(data);
      else reject(Error());
    };
    worker.onerror = () => {
      clearTimeout(timer);
      worker.terminate();
      reject(Error());
    };
    worker.postMessage({bytes, sql}, [bytes]);
  });
}
type Piece = {x: number; y: number; text: string};
export function tableRows(items: Piece[]) {
  const lines: Piece[][] = [];
  for (const item of items.sort((a, b) => b.y - a.y)) {
    const last = lines.at(-1);
    if (last && Math.abs(last[0].y - item.y) < 3) last.push(item);
    else lines.push([item]);
  }
  return lines.map((line) => line.sort((a, b) => a.x - b.x).map((p) => p.text));
}
export async function readPdf(file: File): Promise<Matrix> {
  if (file.size > 12 * 1024 * 1024) throw Error();
  const [engine, worker] = await Promise.all([
    import("pdfjs-dist"),
    import("pdfjs-dist/build/pdf.worker.min.mjs?url"),
  ]);
  engine.GlobalWorkerOptions.workerSrc = worker.default;
  const task = engine.getDocument({data: await file.arrayBuffer()});
  try {
    const pdf = await task.promise;
    if (pdf.numPages > 50) throw Error();
    const rows: string[][] = [];
    let width = 0;
    for (let i = 1; i <= pdf.numPages; i++) {
      const page = await pdf.getPage(i);
      const {items} = await page.getTextContent();
      const pieces = items.flatMap((item) =>
        "str" in item && item.str.trim()
          ? [{x: item.transform[4], y: item.transform[5], text: item.str.trim()}]
          : [],
      );
      for (const row of tableRows(pieces)) {
        width = Math.max(width, row.length);
        rows.push(row);
        if (width * rows.length > 50000) throw Error();
      }
      page.cleanup();
    }
    if (!rows.length) throw Error();
    return rows.map((row) => Array.from({length: width}, (_, i) => row[i] ?? null));
  } finally {
    await task.destroy();
  }
}
