import {afterEach, expect, it, vi} from "vitest";
import {readLibrary} from "./evalLibrary";
import {saveRegression} from "./saveRegression";
import {reportCases, reportDiff} from "./reportDiff";

vi.mock("../../../api", () => ({api: {}, request: vi.fn()}));
afterEach(() => localStorage.clear());

it("adds sanitized run inputs only once and preserves the previous local version", () => {
  expect(saveRegression("a", "run_1", "test password=superprivate")).toBe("saved");
  expect(saveRegression("a", "run_1", "duplicate")).toBe("duplicate");
  saveRegression("a", "run_2", "also test me@example.com");
  const {versions} = readLibrary("a");
  expect(versions.map((v) => v.suite.cases.length)).toEqual([2, 1]);
  expect(versions[0].suite.cases[0].expect).toEqual({run_status: "succeeded"});
  expect(JSON.stringify(versions)).not.toMatch(/superprivate|me@example.com/);
  expect(readLibrary("b").versions).toEqual([]);
  expect(() => saveRegression("a", "run_3", "   ")).toThrow();
});

it("aligns names, tracks missing and failed cases and excludes unpaired costs", () => {
  const a = {name: "a", run_id: "1", passed: true, latency_ms: 7, cost_usd: 3};
  const b = {...a, name: "b", passed: false};
  const base = {suite: "math", results: [a, b], passed: 1, failed: 1, total: 2};
  const after = {
    ...base,
    results: [
      {...b, passed: true},
      {...a, passed: false, latency_ms: 9, cost_usd: null},
    ],
  };
  const left = reportCases(JSON.stringify([base]));
  const diff = reportDiff(left, reportCases(JSON.stringify([after])));
  expect(diff.gate).toBe(false);
  expect(diff.rows.map((r) => r.change)).toEqual(["regressed", "fixed"]);
  expect(diff.cost.count).toBe(1);
  expect(diff.latency.right).toBe("9.0");
  const missing = reportDiff(
    left,
    reportCases(JSON.stringify([{...base, results: [a], total: 1, failed: 0}])),
  );
  expect(missing.gate).toBe(false);
  expect(missing.rows[1].change).toBe("removed");
  for (const invalid of [[], [base, base], [{...base, results: [a, a]}], [{...base, total: 4}]]) {
    expect(() => reportCases(JSON.stringify(invalid))).toThrow();
  }
});
