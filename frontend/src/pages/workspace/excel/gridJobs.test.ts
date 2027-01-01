import {it, expect, vi, afterEach} from "vitest";
import {processWorkbook} from "./gridJobs";

afterEach(() => {
  vi.unstubAllGlobals();
});
function setup() {
  const worker = {terminate: vi.fn(), postMessage: vi.fn(), onmessage: vi.fn(), onerror: vi.fn()};
  vi.stubGlobal(
    "Worker",
    class {
      constructor() {
        return worker;
      }
    },
  );
  return worker;
}
const job = {kind: "open" as const, source: new File([], "test.xlsx")};
it("releases the worker on completion and ignores later cancellation", async () => {
  const worker = setup();
  const controller = new AbortController();
  const result = processWorkbook(job, controller.signal);
  expect(worker.postMessage).toHaveBeenCalledWith(job);
  worker.onmessage({data: {name: "test"}});
  await expect(result).resolves.toEqual({name: "test"});
  controller.abort();
  expect(worker.terminate).toHaveBeenCalledTimes(1);
});
it("terminates pending work without returning partial data", async () => {
  const worker = setup();
  const controller = new AbortController();
  const result = processWorkbook(job, controller.signal);
  controller.abort();
  await expect(result).rejects.toMatchObject({name: "AbortError"});
  expect(worker.terminate).toHaveBeenCalledTimes(1);
});
it("releases resources on a failed structured clone", async () => {
  const worker = setup();
  worker.postMessage.mockImplementation(() => {
    throw Error();
  });
  await expect(processWorkbook(job, new AbortController().signal)).rejects.toThrow("workbook_io");
  expect(worker.terminate).toHaveBeenCalledTimes(1);
});
