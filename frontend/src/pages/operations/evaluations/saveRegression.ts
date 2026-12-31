import {parseSuite, readLibrary, saveVersion, type Suite} from "./evalLibrary";
import {redactEvalText} from "./evalSuite";

export function saveRegression(owner: string, runId: string, prompt: string) {
  const input = redactEvalText(prompt.trim());
  const name = "regression-" + runId;
  if (!input || !runId || name.length > 80) throw new Error("invalid_input");
  const versions = readLibrary(owner).versions.filter((v) => v.suite.name === "run-regressions");
  if (versions.some((v) => v.suite.cases.some((c) => c.name === name))) return "duplicate";
  const previous = versions[0]?.suite.cases ?? [];
  const item = {name, prompt: input, expect: {run_status: "succeeded"}};
  const suite: Suite = {name: "run-regressions", cases: [...previous, item]};
  if (!parseSuite(JSON.stringify(suite))) suite.cases = [item];
  saveVersion(owner, JSON.stringify(suite));
  return "saved";
}
