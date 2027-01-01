import {openGrid, gridFile} from "./gridIO";
import {combineBooks} from "./gridBatch";
import {pivotFile} from "./gridPivot";
import type {Job} from "./gridJobs";

self.onmessage = async ({data}: MessageEvent<Job>) => {
  try {
    switch (data.kind) {
      case "pivot":
        self.postMessage(await pivotFile(data));
        break;
      case "open":
        self.postMessage(await openGrid(data.source));
        break;
      case "export":
        self.postMessage(await gridFile(data.data));
        break;
      case "merge":
        self.postMessage(await combineBooks(data.files));
        break;
    }
  } catch {
    self.postMessage(null);
  }
};
