type Case = {
  suite: string;
  name: string;
  passed: boolean;
  latency_ms?: number | null;
  cost_usd?: number | null;
};
export function reportCases(raw: string) {
  const suites = JSON.parse(raw);
  const result = new Map<string, Case>();
  const names = new Set<string>();
  if (!Array.isArray(suites) || !suites.length) throw new Error("empty");
  for (const suite of suites) {
    if (
      typeof suite.suite !== "string" ||
      !suite.suite.trim() ||
      names.has(suite.suite) ||
      !Array.isArray(suite.results) ||
      !suite.results.length ||
      suite.total !== suite.results.length
    )
      throw new Error("suite");
    names.add(suite.suite);
    let passed = 0;
    for (const row of suite.results) {
      const key = JSON.stringify([suite.suite, row.name]);
      if (
        typeof row.name !== "string" ||
        !row.name.trim() ||
        result.has(key) ||
        typeof row.passed !== "boolean" ||
        !row.run_id
      )
        throw new Error("case");
      for (const n of [row.latency_ms, row.cost_usd])
        if (n != null && (!Number.isFinite(n) || n < 0)) throw new Error("metric");
      passed += Number(row.passed);
      result.set(key, {
        suite: suite.suite,
        name: row.name,
        passed: row.passed,
        latency_ms: row.latency_ms,
        cost_usd: row.cost_usd,
      });
    }
    if (passed !== suite.passed || suite.failed !== suite.total - passed) throw new Error("total");
  }
  return result;
}
export function reportDiff(a: Map<string, Case>, b: Map<string, Case>) {
  const rows = Array.from(new Set([...a.keys(), ...b.keys()]), (key) => {
    const left = a.get(key),
      right = b.get(key);
    const change = !left
      ? "added"
      : !right
        ? "removed"
        : left.passed === right.passed
          ? "same"
          : right.passed
            ? "fixed"
            : "regressed";
    return {key, left, right, change};
  });
  const metric = (field: "latency_ms" | "cost_usd") => {
    const both = rows.filter((r) => r.left?.[field] != null && r.right?.[field] != null);
    const value = (side: "left" | "right") => {
      const ns = both.map((r) => Number(r[side]?.[field])).sort((x, y) => x - y);
      return !ns.length
        ? "—"
        : field === "latency_ms"
          ? ns[Math.ceil(ns.length * 0.95) - 1].toFixed(1)
          : ns.reduce((x, y) => x + y, 0).toFixed(6);
    };
    return {count: both.length, left: value("left"), right: value("right")};
  };
  return {
    rows,
    gate: rows.every((r) => r.right?.passed),
    latency: metric("latency_ms"),
    cost: metric("cost_usd"),
  };
}
