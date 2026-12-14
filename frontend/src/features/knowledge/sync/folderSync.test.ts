import {expect, it} from "vitest";
import type {KnowledgeFolderSyncEntry} from "../../../types";
import {planFolderSync} from "./folderSync";
import type {LocalKnowledgeDirectory} from "../local-files/localDirectory";

const directory: LocalKnowledgeDirectory = {
  path: "sample",
  files: ["new.md", "changed.md", "same.md", "retry.md"].map((relativePath) => ({relativePath, size: 1})),
  skippedFiles: 1,
  skippedEntries: [{relativePath: "blocked", reason: "symlink"}],
  truncated: false,
};
const entries: KnowledgeFolderSyncEntry[] = [
  "changed.md",
  "same.md",
  "retry.md",
  "gone.md",
  "blocked/nested.md",
].map((relativePath) => ({
  id: relativePath,
  sync_relative_path: relativePath,
  sync_digest: "known",
  index_status: "ready",
  update_status: relativePath === "retry.md" ? "failed" : "",
}));
const hashed = directory.files.map(({relativePath}) => ({
  relativePath,
  digest: relativePath === "changed.md" ? "different" : "known",
}));

it("separates new, changed, unchanged and missing files without deleting skipped paths", () => {
  const plan = planFolderSync(directory, hashed, entries, false);
  expect(plan.added.map((file) => file.relativePath)).toEqual(["new.md"]);
  expect(plan.changed.map((file) => file.relativePath)).toEqual(["changed.md", "retry.md"]);
  expect(plan.unchanged).toBe(1);
  expect(plan.removed.map((file) => file.sync_relative_path)).toEqual(["gone.md"]);
});

it("suppresses removal on unreadable or truncated scans", () => {
  for (const plan of [
    planFolderSync({...directory, truncated: true}, hashed, entries, false),
    planFolderSync({...directory, skippedFiles: 2}, hashed, entries, false),
    planFolderSync(directory, hashed, entries, true),
  ]) {
    expect(plan.removed).toEqual([]);
    expect(plan.deletionBlocked).toBe(true);
  }
});
