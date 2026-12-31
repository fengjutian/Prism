import {tr} from "../../../preferences/translator";
export type Matrix = (string | number | boolean | null)[][];
const blank = (x: unknown) => x == null || String(x).trim() === "";
const numeric = (x: unknown) => !blank(x) && typeof x !== "boolean" && Number.isFinite(Number(x));
export function analyzeGrid(
  rows: Matrix,
  mode: string,
  a: number,
  b: number,
  other: Matrix = [],
  aggregate = "sum",
): Matrix {
  const [header, ...body] = rows;
  if (
    !body.length ||
    header[a] === undefined ||
    (header[b] === undefined && !["trim", "mask", "unique", "fill", "quality", "diff"].includes(mode))
  )
    throw Error();
  const seen = new Set<string>();
  const values = body.filter((r) => numeric(r[b])).map((r) => Number(r[b]));
  const mean = values.reduce((s, v) => s + v, 0) / values.length;
  const sigma = Math.sqrt(values.reduce((s, v) => s + (v - mean) ** 2, 0) / values.length);
  switch (mode) {
    case "trim":
      return rows.map((row) => row.map((v) => (typeof v === "string" ? v.trim() : v)));
    case "mask":
      return [
        header,
        ...body.map((row) =>
          row.map((v, i) =>
            i !== a || blank(v)
              ? v
              : String(v).length < 5
                ? "***"
                : `${String(v).slice(0, 2)}***${String(v).slice(-2)}`,
          ),
        ),
      ];
    case "fill": {
      let last: Matrix[number][number] = null;
      return [
        header,
        ...body.map((row) =>
          row.map((v, i) => {
            if (i !== a) return v;
            if (!blank(v)) last = v;
            return last;
          }),
        ),
      ];
    }
    case "unique":
      return [
        header,
        ...body.filter((row) => {
          const key = JSON.stringify(row[a]);
          if (blank(row[a])) return true;
          if (seen.has(key)) return false;
          seen.add(key);
          return true;
        }),
      ];
    case "quality":
      return [
        [tr("字段"), tr("空值"), tr("重复值"), tr("数值数量")],
        ...header.map((h, i) => {
          const list = body.map((r) => r[i]).filter((v) => !blank(v));
          return [
            h,
            body.length - list.length,
            list.length - new Set(list).size,
            list.filter(numeric).length,
          ];
        }),
      ];
    case "pivot": {
      const groups = new Map<Matrix[number][number], number[]>();
      for (const row of body) {
        const g = groups.get(row[a]) ?? [];
        if (aggregate === "count" || numeric(row[b])) g.push(Number(row[b]));
        groups.set(row[a], g);
      }
      return [
        [header[a], header[b]],
        ...Array.from(groups, ([key, g]) => [
          key,
          aggregate === "count"
            ? g.length
            : !g.length
              ? null
              : g.reduce((s, v) => s + v, 0) / (aggregate === "avg" ? g.length : 1),
        ]),
      ];
    }
    case "anomaly":
      if (!sigma) throw Error();
      return [
        [...header, "Z"],
        ...body
          .filter((r) => numeric(r[b]) && Math.abs(Number(r[b]) - mean) >= 2 * sigma)
          .map((r) => [...r, (Number(r[b]) - mean) / sigma]),
      ];
    case "forecast": {
      const n = values.length;
      if (n < 2 || n !== body.length) throw Error();
      const m = (n - 1) / 2;
      const slope = (values.reduce((s, y, i) => s + (i - m) * (y - mean), 0) * 12) / (n * (n * n - 1));
      return [[tr("期次"), header[b]], ...[n, n + 1, n + 2].map((i) => [i + 1, mean + slope * (i - m)])];
    }
    case "correlation": {
      const pairs = body.filter((r) => numeric(r[a]) && numeric(r[b]));
      const avg = (i: number) => pairs.reduce((s, r) => s + Number(r[i]), 0) / pairs.length;
      const x = avg(a),
        y = avg(b);
      const cov = (i: number, j: number, u: number, v: number) =>
        pairs.reduce((s, r) => s + (Number(r[i]) - u) * (Number(r[j]) - v), 0);
      const result = cov(a, b, x, y) / Math.sqrt(cov(a, a, x, x) * cov(b, b, y, y));
      if (!Number.isFinite(result)) throw Error();
      return [
        [tr("相关系数"), result],
        [tr("样本量"), pairs.length],
      ];
    }
    case "reconcile": {
      const index = (data: Matrix) => {
        const map = new Map<string, number>();
        for (const row of data.slice(1)) {
          const key = String(row[a]);
          if (blank(row[a]) || map.has(key) || !numeric(row[b])) throw Error();
          map.set(key, Number(row[b]));
        }
        return map;
      };
      const left = index(rows),
        right = index(other);
      return [
        [header[a], tr("本表"), tr("对照表"), tr("差额")],
        ...Array.from(new Set([...left.keys(), ...right.keys()]), (k) => [
          k,
          left.get(k) ?? null,
          right.get(k) ?? null,
          (left.get(k) ?? 0) - (right.get(k) ?? 0),
        ]),
      ];
    }
    case "diff": {
      const result: Matrix = [[tr("相对行"), tr("相对列"), tr("本表"), tr("对照表")]];
      for (let r = 0; r < Math.max(rows.length, other.length); r++)
        for (let c = 0; c < Math.max(rows[r]?.length ?? 0, other[r]?.length ?? 0); c++) {
          const x = rows[r]?.[c] ?? null,
            y = other[r]?.[c] ?? null;
          if (x !== y) result.push([r + 1, c + 1, x, y]);
        }
      return result;
    }
    default:
      throw Error();
  }
}
