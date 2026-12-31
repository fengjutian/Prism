import {columnLabel, coordinate} from "./sheetCoordinates";
import type {CellChange} from "./workbookEdit";
import type {workbookPreview} from "./workbookPreview";

type Grid = ReturnType<ReturnType<typeof workbookPreview>[number]["read"]>;
type Value = number | "text" | null;
type Problem = "cycle" | "unsupported" | "zero" | "limit" | "error";
class CalculationError extends Error {
  constructor(readonly reason: Problem) {
    super(reason);
  }
}
function unsupported(): never {
  throw new CalculationError("unsupported");
}
function numeric(value: Value) {
  if (value === "text") unsupported();
  return value ?? 0;
}
function finite(n: number) {
  if (!Number.isFinite(n)) throw new CalculationError("error");
  return n;
}

// A bounded arithmetic grammar. Only same-sheet A1 references can read data.
function evaluate(source: string, read: (address: string) => Value): number {
  if (source.length > 2048) throw new CalculationError("limit");
  const tokens =
    source.toUpperCase().match(/\$?[A-Z]{1,3}\$?\d+|[A-Z]+|(?:\d+\.?\d*|\.\d+)(?:E[+-]?\d+)?|[^\s]/g) ?? [];
  if (tokens.length > 256) throw new CalculationError("limit");
  let cursor = 0;
  const take = (token: string) => {
    if (tokens[cursor] !== token) return false;
    cursor++;
    return true;
  };
  const isRef = (token: string) => /^\$?[A-Z]{1,3}\$?[1-9]\d*$/.test(token);
  function aggregate(name: string) {
    if (!["SUM", "AVERAGE", "MIN", "MAX", "COUNT"].includes(name) || !take("(")) unsupported();
    let sum = 0,
      count = 0,
      min = Infinity,
      max = -Infinity;
    function add(value: Value) {
      if (typeof value !== "number") return;
      count++;
      sum += value;
      min = Math.min(min, value);
      max = Math.max(max, value);
    }
    do {
      if (isRef(tokens[cursor]) && tokens[cursor + 1] === ":") {
        const a = coordinate(tokens[cursor].replaceAll("$", ""));
        const b = coordinate(tokens[cursor + 2].replaceAll("$", ""));
        cursor += 3;
        for (let row = Math.min(a.row, b.row); row <= Math.max(a.row, b.row); row++) {
          for (let col = Math.min(a.col, b.col); col <= Math.max(a.col, b.col); col++)
            add(read(columnLabel(col) + row));
        }
      } else if (isRef(tokens[cursor]) && [",", ")"].includes(tokens[cursor + 1])) {
        add(read(tokens[cursor++].replaceAll("$", "")));
      } else add(expression());
    } while (take(","));
    if (!take(")")) unsupported();
    if (name === "COUNT") return count;
    if (name === "AVERAGE") {
      if (!count) throw new CalculationError("zero");
      return finite(sum / count);
    }
    if (name === "MAX") return count ? max : 0;
    if (name === "MIN") return count ? min : 0;
    return finite(sum);
  }
  function factor(): number {
    if (take("-")) return -factor();
    if (take("+")) return factor();
    let value: number;
    if (take("(")) {
      value = expression();
      if (!take(")")) unsupported();
    } else {
      const token = tokens[cursor++];
      if (!token) unsupported();
      if (isRef(token)) value = numeric(read(token.replaceAll("$", "")));
      else if (/^[\d.]/.test(token)) value = finite(Number(token));
      else value = aggregate(token);
    }
    if (take("%")) value /= 100;
    return value;
  }
  function term() {
    let value = factor();
    while (true) {
      if (take("*")) value = finite(value * factor());
      else if (take("/")) {
        const divisor = factor();
        if (!divisor) throw new CalculationError("zero");
        value = finite(value / divisor);
      } else return value;
    }
  }
  function expression() {
    let value = term();
    while (true) {
      if (take("+")) value = finite(value + term());
      else if (take("-")) value = finite(value - term());
      else return value;
    }
  }
  const result = expression();
  if (cursor !== tokens.length) unsupported();
  return result;
}

export function sheetCalculator(grid: Grid, changes: ReadonlyMap<string, CellChange>) {
  const rows = grid.byRow;
  const cache = new Map<string, Value>();
  const visiting = new Set<string>();
  let remaining = 25000;
  function read(address: string): Value {
    if (--remaining < 0 || visiting.size > 48) throw new CalculationError("limit");
    if (visiting.has(address)) throw new CalculationError("cycle");
    if (cache.has(address)) return cache.get(address) ?? null;
    const pos = coordinate(address);
    const row = rows.get(pos.row);
    const edit = changes.get(address);
    const raw = edit?.value ?? row?.cells[pos.col] ?? "";
    const kind = edit ? (edit.numeric ? "numeric" : "text") : row?.kinds[pos.col];
    let value: Value = null;
    if (kind === "formula") {
      visiting.add(address);
      try {
        value = evaluate(raw.slice(1), read);
      } finally {
        visiting.delete(address);
      }
    } else if (kind === "error") throw new CalculationError("error");
    else if (raw !== "") value = kind === "numeric" ? finite(Number(raw)) : "text";
    cache.set(address, value);
    return value;
  }
  return function calculateSelection(area: {left: number; right: number; top: number; bottom: number}) {
    try {
      const {left, right, top, bottom} = area;
      let count = 0,
        sum = 0,
        min = Infinity,
        max = -Infinity,
        filled = 0;
      for (let row = top; row <= bottom; row++) {
        for (let col = left; col <= right; col++) {
          const value = read(columnLabel(col) + row);
          if (value !== null) filled++;
          if (typeof value !== "number") continue;
          count++;
          sum = finite(sum + value);
          min = Math.min(min, value);
          max = Math.max(max, value);
        }
      }
      return {
        ok: true as const,
        count,
        filled,
        sum,
        min: count ? min : null,
        max: count ? max : null,
        average: count ? sum / count : null,
      };
    } catch (error) {
      return {
        ok: false as const,
        problem: error instanceof CalculationError ? error.reason : ("unsupported" as const),
      };
    }
  };
}
