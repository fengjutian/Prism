import type {AnalysisJob} from "./gridJobs";
import {commandPreview} from "./gridCommands";
import {analyzeGrid} from "./gridAnalysis";
export function calculatePreview(job: AnalysisJob) {
  const {rows, mode, key, value, other, aggregate, command} = job;
  return command === undefined
    ? {output: analyzeGrid(rows, mode, key, value, other, aggregate), diff: undefined}
    : commandPreview(command, rows, key, value);
}
