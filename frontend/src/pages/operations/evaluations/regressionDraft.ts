import type {Suite} from "./evalLibrary";
import type {Batch} from "./evalTrends";

export function regressionDraft(suite: Suite, batch: Batch) {
  const cases = suite.cases
    .filter((_, i) => batch.results[i].failures.length)
    .map(({name, prompt, expect}) => ({name, prompt, expect}));
  return JSON.stringify({name: "regression-" + batch.id.slice(0, 8), cases});
}

export function regressionCount(current: Batch, previous: Batch) {
  return current.results.filter((r, i) => r.failures.length && !previous.results[i].failures.length).length;
}
