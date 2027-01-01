import {openGrid, gridFile} from "./gridIO";
import {combineBooks} from "./gridBatch";
import type {Job} from "./gridJobs";

self.onmessage = async ({data}: MessageEvent<Job>) => {
  try {
    switch (data.kind) {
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
