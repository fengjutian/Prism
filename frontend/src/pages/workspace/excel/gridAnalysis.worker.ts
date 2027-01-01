import {setTranslator} from "../../../preferences/translator";
import type {AnalysisJob} from "./gridJobs";
import {calculatePreview} from "./gridPreview";
self.onmessage = ({data}: MessageEvent<AnalysisJob>) => {
  try {
    setTranslator(data.language);
    self.postMessage(calculatePreview(data));
  } catch {
    self.postMessage(null);
  }
};
