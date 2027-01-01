import type {IWorkbookData, ICellData} from "@univerjs/presets";
import {shareRows} from "./gridHistory";

type Rows = Record<number, Record<number, ICellData>>;
type Block = [string, number];
type Manifest = {format: "blocks-v2"; book: IWorkbookData; blocks: Block[]; revision: string};
const span = 128;
// The editor supplies immutable snapshots. Losing this weak cache only costs a full rewrite.
let last: {key: string; revision: string; book: WeakRef<IWorkbookData>} | undefined;

function saveBlocks(store: IDBObjectStore, key: string, value: IWorkbookData, old?: Manifest) {
  const previous = old && last?.key === key && last.revision === old.revision ? last.book.deref() : undefined;
  const shared = previous ? shareRows(previous, value) : value;
  const sheets = {...shared.sheets};
  const blocks: Block[] = [];
  const stale = new Map(old?.blocks.map((b) => [JSON.stringify(b), b]));
  for (const [id, sheet] of Object.entries(sheets)) {
    if (!sheet?.cellData) continue;
    const before = previous?.sheets[id]?.cellData;
    const groups = new Map<number, Rows>();
    for (const [row, cells] of Object.entries(sheet.cellData)) {
      const index = Math.floor(Number(row) / span);
      let group = groups.get(index);
      if (!group) {
        group = {};
        groups.set(index, group);
      }
      group[+row] = cells;
    }
    const dirty = new Set<number>();
    if (before)
      for (const row of Object.keys(before)) {
        if (!Object.hasOwn(sheet.cellData, row)) dirty.add(Math.floor(+row / span));
      }
    for (const [index, rows] of groups) {
      const block: Block = [id, index];
      blocks.push(block);
      const existed = stale.delete(JSON.stringify(block));
      if (!existed || !before || dirty.has(index) || Object.keys(rows).some((r) => before[+r] !== rows[+r])) {
        store.put(rows, [key, id, index]);
      }
    }
    sheets[id] = {...sheet, cellData: {}};
  }
  for (const block of stale.values()) store.delete([key, ...block]);
  const manifest: Manifest = {
    format: "blocks-v2",
    book: {...shared, sheets},
    blocks,
    revision: crypto.getRandomValues(new Uint32Array(4)).join("-"),
  };
  store.put(manifest, key);
  return manifest.revision;
}

export function draftStore(key: string, value?: IWorkbookData | null) {
  return new Promise<IWorkbookData | undefined>((resolve, reject) => {
    const opening = indexedDB.open("prism-excel", 2);
    opening.onupgradeneeded = () => {
      if (!opening.result.objectStoreNames.contains("drafts")) opening.result.createObjectStore("drafts");
    };
    opening.onerror = () => reject(opening.error);
    opening.onsuccess = () => {
      const db = opening.result;
      const tx = db.transaction("drafts", value === undefined ? "readonly" : "readwrite");
      db.close();
      const store = tx.objectStore("drafts");
      let result: IWorkbookData | undefined;
      let revision: string | undefined;
      let failure: unknown;
      function abort(error: unknown) {
        failure = error;
        tx.abort();
      }
      tx.onabort = () => reject(failure ?? tx.error ?? new Error("draft_aborted"));
      tx.oncomplete = () => {
        if (value === null && last?.key === key) last = undefined;
        if (value && revision !== undefined) last = {key, revision, book: new WeakRef(value)};
        resolve(result);
      };
      const request = store.get(key);
      request.onsuccess = () => {
        try {
          const old: Manifest | undefined =
            request.result?.format === "blocks-v2" ? request.result : undefined;
          if (value === null) {
            for (const block of old?.blocks ?? []) store.delete([key, ...block]);
            store.delete(key);
          } else if (value !== undefined) {
            revision = saveBlocks(store, key, value, old);
          } else if (!old) {
            // Legacy version 1 drafts migrate only after a successful save.
            result = request.result;
          } else {
            result = old.book;
            for (const [id, index] of old.blocks) {
              const read = store.get([key, id, index]);
              read.onsuccess = () => {
                try {
                  const cells = old.book.sheets[id]?.cellData;
                  if (!cells || !read.result) throw Error("draft_missing_block");
                  Object.assign(cells, read.result);
                } catch (error) {
                  abort(error);
                }
              };
            }
          }
        } catch (error) {
          abort(error);
        }
      };
    };
  });
}
