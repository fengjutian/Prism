import type {IWorkbookData} from "@univerjs/presets";
import type {Matrix} from "./gridAnalysis";
import {useCallback, useRef, useState, useEffect} from "react";

export type AnalysisJob = {
  kind: "analysis";
  rows: Matrix;
  other: Matrix;
  mode: string;
  key: number;
  value: number;
  command?: string;
  aggregate: string;
  language: import("../../../preferences/translator").Language;
};
export type Job =
  | import("./gridPivot").PivotJob
  | AnalysisJob
  | {kind: "open"; source: File}
  | {kind: "export"; data: IWorkbookData}
  | {kind: "merge"; files: File[]};
type Results = {
  pivot: File;
  open: Partial<IWorkbookData>;
  export: File;
  merge: Matrix;
  analysis: {output: Matrix; diff?: Matrix};
};

export function processWorkbook<J extends Job>(job: J, signal: AbortSignal) {
  return new Promise<Results[J["kind"]]>((resolve, reject) => {
    signal.throwIfAborted();
    const worker =
      job.kind === "analysis"
        ? new Worker(new URL("./gridAnalysis.worker.ts", import.meta.url), {type: "module"})
        : new Worker(new URL("./gridIO.worker.ts", import.meta.url), {type: "module"});
    function finish() {
      signal.removeEventListener("abort", cancel);
      worker.terminate();
    }
    function cancel() {
      finish();
      reject(signal.reason);
    }
    function fail() {
      finish();
      reject(new Error("workbook_io"));
    }
    signal.addEventListener("abort", cancel, {once: true});
    worker.onerror = fail;
    worker.onmessageerror = fail;
    worker.onmessage = ({data}) => {
      if (data == null) {
        fail();
        return;
      }
      finish();
      resolve(data);
    };
    try {
      worker.postMessage(job);
    } catch {
      fail();
    }
  });
}
export function useGridJob() {
  const active = useRef<AbortController | null>(null);
  const [pending, setPending] = useState(false);
  const cancel = useCallback(() => active.current?.abort(), []);
  useEffect(() => cancel, [cancel]);
  const execute = useCallback(
    async <J extends Job>(job: J) => {
      const controller = new AbortController();
      cancel();
      active.current = controller;
      setPending(true);
      try {
        return await processWorkbook(job, controller.signal);
      } finally {
        if (active.current === controller) {
          active.current = null;
          setPending(false);
        }
      }
    },
    [cancel],
  );
  return {pending, cancel, execute};
}
