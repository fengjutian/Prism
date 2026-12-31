import type {ToolResultEntry} from "../../../types";

type Role = "final" | "draft" | "test" | "preview" | "previous" | "file";
type Attachment = {
  id: string;
  filename: string;
  role: Role;
  hidden: boolean;
  family: string;
  order: number;
  outline?: boolean;
  progress?: {done: number; total: number};
};
const office = /\.(pptx|docx|xlsx|vsdx)$/i;

function accepted(value: unknown) {
  if (!value || typeof value !== "object") return false;
  const report = value as Record<string, unknown>;
  return (
    report.passed === true &&
    report.delivery_status === "ready" &&
    report.technical_passed !== false &&
    report.visual_passed !== false &&
    (!report.errors || (Array.isArray(report.errors) && !report.errors.length)) &&
    (!report.revision_pages || (Array.isArray(report.revision_pages) && !report.revision_pages.length))
  );
}

export function runDeliverables(results: readonly ToolResultEntry[]) {
  const files = new Map<string, Attachment>();
  const reports = new Map<string, boolean>();
  const parents = new Map<string, string>();
  for (const [order, {tool, status, result}] of results.entries()) {
    if (status !== "succeeded" || !result || typeof result !== "object") continue;
    const data = result as Record<string, unknown>;
    const {artifact_id: id, filename, source_artifact_id: source, validated_artifact_id: checked} = data;
    if (typeof checked === "string" && (tool === "ppt.validate" || tool === "ppt.finalize")) {
      reports.set(checked, accepted(data));
    }
    if (typeof id !== "string" || !id || typeof filename !== "string" || !filename) continue;
    // Sending the same attachment again must never replace its validation evidence.
    if (data.validation && tool !== "send_file_to_user") reports.set(id, accepted(data.validation));
    if (files.has(id)) continue;
    const ext = filename.match(office)?.[1].toLowerCase() ?? "";
    const stem = filename.replace(office, "").replace(/_\d{4}-\d\d-\d\d_\d{4}(?:\d\d)?$/, "");
    const test = /测试稿|测试版|测试$|(?:^|[ _-])(?:test|probe)(?:$|[ _-])/i.test(stem);
    const preview =
      /^ppt\.(?:ai_review|render|visual_review|compare)$/.test(tool) ||
      (/\.(png|jpe?g|webp|zip|pdf)$/i.test(filename) && /preview|ai_review|预览图/i.test(filename));
    const role: Role = preview ? "preview" : ext ? (test ? "test" : "draft") : "file";
    const family = ext + ":" + stem.replace(/_(正式版|草稿|测试稿)$/, "").toLowerCase();
    if (typeof source === "string" && source !== id && ext) parents.set(id, source);
    const attachment: Attachment = {id, filename, role, hidden: false, family, order};
    if (ext === "docx") {
      const validation = data.validation as Record<string, unknown> | undefined;
      const total = validation?.chapter_count;
      const pending = validation?.pending;
      if (tool === "word.create_report" || /^word-create_report\.docx$/i.test(filename))
        attachment.outline = true;
      if (
        typeof total === "number" &&
        Number.isInteger(total) &&
        total > 0 &&
        Array.isArray(pending) &&
        pending.length <= total
      ) {
        attachment.progress = {done: total - pending.length, total};
        attachment.outline = pending.length === total;
      }
    }
    files.set(id, attachment);
  }
  const list = Array.from(files.values());
  const docs = list.filter((f) => f.role === "draft" || f.role === "test");
  if (!docs.length) return list;
  const winners = new Map<string, Attachment>();
  const lastByName = new Map<string, string>();
  for (const file of docs) {
    const parent = files.get(parents.get(file.id) ?? "");
    if (parent && parent.family.split(":")[0] === file.family.split(":")[0]) file.family = parent.family;
    const family = lastByName.get(file.filename) ?? file.family;
    lastByName.set(file.filename, family);
    file.family = family;
    if (file.role === "test") continue;
    const passed = reports.get(file.id) === true;
    const previous = winners.get(family);
    if (passed || !previous || previous.role !== "final") {
      if (previous?.role === "final") previous.role = "previous";
      file.role = passed ? "final" : "draft";
      winners.set(family, file);
    }
  }
  const hasFinal = Array.from(winners.values()).some((f) => f.role === "final");
  const fallback = docs.filter((f) => f.role !== "test").at(-1) ?? docs.at(-1);
  for (const file of list) {
    if (file.role === "file") continue;
    file.hidden = hasFinal ? file.role !== "final" : file !== fallback;
    if (file.role !== "final")
      file.filename = file.filename.replace(/_正式版(?=_\d{4}-\d\d-\d\d_\d{4,6}\.)/, "");
    if (file.role === "final")
      file.filename = file.filename.replace(/_草稿(?=_\d{4}-\d\d-\d\d_\d{4,6}\.)/, "");
  }
  return list.sort((a, b) => Number(a.hidden) - Number(b.hidden) || a.order - b.order);
}
