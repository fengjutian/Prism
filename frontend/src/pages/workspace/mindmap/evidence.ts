import type {MessageCitation} from "../../../types";

export type Evidence = {sources?: MessageCitation[]; contributors?: string[]};
const identifier = /^[A-Za-z0-9_-]{1,100}$/;
export function readEvidence(data: Evidence): Evidence {
  const result: Evidence = {};
  if (data.sources !== undefined) {
    if (!Array.isArray(data.sources) || data.sources.length > 20) throw Error();
    if (data.sources.length)
      result.sources = data.sources.map(({base_id, document_id, chunk_id, label, document, seq}) => {
        if (
          ![base_id, document_id, chunk_id].every(
            (value) => typeof value === "string" && identifier.test(value),
          ) ||
          chunk_id.length > 64 ||
          typeof label !== "string" ||
          !/^([KFGC])\d{1,5}$/.test(label) ||
          typeof document !== "string" ||
          document.length > 512 ||
          !Number.isSafeInteger(seq) ||
          seq < 0
        )
          throw Error();
        return {base_id, document_id, chunk_id, label, document, seq};
      });
  }
  if (data.contributors !== undefined) {
    if (
      !Array.isArray(data.contributors) ||
      data.contributors.length > 8 ||
      !data.contributors.every((n) => typeof n === "string" && n.trim() && n.length <= 160)
    )
      throw Error();
    if (data.contributors.length) result.contributors = [...new Set(data.contributors)];
  }
  return result;
}

// Do not pass document identifiers and author metadata to another model.
export function withoutEvidence(key: string, value: unknown) {
  return key === "sources" || key === "contributors" ? undefined : value;
}
