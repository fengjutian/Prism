import {useEffect, useState} from "react";

export type DataTableViewState = {
  search?: string;
  page?: number;
  pageSize?: number;
  sorting?: {key: string; order: "asc" | "desc"}[];
  filters?: Record<string, unknown>;
  columns?: Record<string, boolean>;
};
export type DataTableRequest<T> = (
  state: DataTableViewState,
  signal: AbortSignal,
) => Promise<{rows: T[]; total: number}>;

const cell = (value: unknown) =>
  value == null ? "" : typeof value === "object" ? JSON.stringify(value) : String(value);
const escapeCsv = (value: unknown) => `"${cell(value).replaceAll('"', '""')}"`;
export function dataToCsv<T extends object>(rows: T[], columns?: (keyof T)[]) {
  const keys = columns ?? (Object.keys(rows[0] ?? {}) as (keyof T)[]);
  return [
    keys.map(escapeCsv).join(","),
    ...rows.map((row) => keys.map((key) => escapeCsv(row[key])).join(",")),
  ].join("\r\n");
}
export function dataToExcelHtml<T extends object>(rows: T[], columns?: (keyof T)[]) {
  const keys = columns ?? (Object.keys(rows[0] ?? {}) as (keyof T)[]);
  const html = (value: unknown) =>
    cell(value).replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;");
  return `<!doctype html><meta charset="utf-8"><table><thead><tr>${keys.map((key) => `<th>${html(key)}</th>`).join("")}</tr></thead><tbody>${rows.map((row) => `<tr>${keys.map((key) => `<td>${html(row[key])}</td>`).join("")}</tr>`).join("")}</tbody></table>`;
}
export function downloadText(
  content: string,
  filename = "export.txt",
  type = "text/plain;charset=utf-8",
) {
  const blob = new Blob([content], {type});
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
}
export function downloadTable<T extends object>(rows: T[], format: "csv" | "excel", filename = "export") {
  const content = format === "csv" ? dataToCsv(rows) : dataToExcelHtml(rows);
  const blob = new Blob([content], {
    type: format === "csv" ? "text/csv;charset=utf-8" : "application/vnd.ms-excel;charset=utf-8",
  });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = `${filename}.${format === "csv" ? "csv" : "xls"}`;
  link.click();
  URL.revokeObjectURL(url);
}

export function useDataTableState(
  key: string,
  initial: DataTableViewState = {},
  options?: {url?: boolean; storage?: Storage},
) {
  const storage = options?.storage ?? (typeof localStorage === "undefined" ? undefined : localStorage);
  const [state, setState] = useState<DataTableViewState>(() => {
    try {
      if (options?.url && typeof location !== "undefined") {
        const encoded = new URL(location.href).searchParams.get(key);
        if (encoded) {
          const decoded = decodeURIComponent(escape(atob(encoded)));
          return {...initial, ...JSON.parse(decoded)};
        }
      }
      const saved = storage?.getItem(key);
      return saved ? {...initial, ...JSON.parse(saved)} : initial;
    } catch {
      return initial;
    }
  });
  useEffect(() => {
    storage?.setItem(key, JSON.stringify(state));
    if (options?.url && typeof history !== "undefined") {
      const url = new URL(location.href);
      url.searchParams.set(key, btoa(unescape(encodeURIComponent(JSON.stringify(state)))));
      history.replaceState(null, "", url);
    }
  }, [key, options?.url, state, storage]);
  return [state, setState] as const;
}

export function useDataTableRequest<T>(request: DataTableRequest<T>, state: DataTableViewState) {
  const [result, setResult] = useState<{rows: T[]; total: number; loading: boolean; error?: unknown}>({
    rows: [],
    total: 0,
    loading: true,
  });
  useEffect(() => {
    const controller = new AbortController();
    setResult((current) => ({...current, loading: true, error: undefined}));
    request(state, controller.signal).then(
      (next) => setResult({...next, loading: false}),
      (error) => {
        if (!controller.signal.aborted) setResult((current) => ({...current, loading: false, error}));
      },
    );
    return () => controller.abort();
  }, [request, state]);
  return result;
}
