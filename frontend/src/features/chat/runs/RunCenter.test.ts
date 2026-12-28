import {expect, it} from "vitest";
import type {Artifact, Run, ToolInvocation} from "../../../types";
import {artifactVersions} from "../composer/ChatArtifacts";
import {suggestedTools, reviewFailure} from "./RunCenter";
import {restoreDesk, deskFor, forgetDesk, patchDesk, enqueue, takeNext} from "../tasks/taskState";

it("restores pending tasks paused and isolates owners", () => {
  localStorage.clear();
  forgetDesk();
  restoreDesk("alice", "c");
  enqueue("c", "later", true);
  const saved = {
    criteria: [{label: "check", passed: true}],
    criteriaDraft: "test",
    versions: [{id: "d", title: "copy"}],
  };
  patchDesk("c", saved);
  forgetDesk();
  restoreDesk("bob", "c");
  expect(deskFor("c").queue).toHaveLength(0);
  restoreDesk("alice", "c");
  expect(deskFor("c")).toMatchObject({...saved, paused: true, queue: [{text: "later"}]});
  takeNext("c");
  expect(deskFor("c").queue).toHaveLength(1);
  forgetDesk("c");
  restoreDesk("alice", "c");
  expect(deskFor("c").queue).toHaveLength(0);
  forgetDesk();
});

it("suggests only matching tools and identifies permission failures", () => {
  expect(suggestedTools("你好")).toEqual([]);
  expect(suggestedTools("修改代码并运行测试")).toEqual(["local_directory.modify", "shell.exec"]);
  expect(reviewFailure({} as Run, [{status: "denied"} as ToolInvocation]).advice).toContain("权限");
});

it("groups versions by full path before applying search filters", () => {
  const items = ["a/x.png", "b/x.png", "a/x.png", "a/n.txt"].map(
    (path, i) => ({path, run_id: "run" + i, created_at: new Date(i).toISOString()}) as Artifact,
  );
  expect(artifactVersions(items, "", true, true).map((r) => r.item.run_id)).toEqual(["run2", "run1"]);
  expect(artifactVersions(items, "RUN0", false, false)[0]).toMatchObject({version: 1, count: 2});
});
