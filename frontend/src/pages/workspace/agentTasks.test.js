import {expect, it} from "vitest";
import {taskForAgent} from "./agentTasks";

import {readdirSync, readFileSync} from "node:fs";
import {join} from "node:path";

const library = "../backend/app/agent_templates/library";

it("中英文内置角色都有完整的推荐任务", () => {
  const templates = ["zh", "en"].flatMap((lang) =>
    readdirSync(join(library, lang), {recursive: true, encoding: "utf8"})
      .filter((file) => file.endsWith(".md"))
      .map((file) => join(library, lang, file)),
  );
  expect(templates.length).toBeGreaterThan(500);
  for (const path of templates) {
    const source = readFileSync(path, "utf8");
    const name = source
      .match(/^name: (.+)$/m)?.[1]
      .trim()
      .replace(/^["']|["']$/g, "");
    expect(name, path).toBeTruthy();
    const task = taskForAgent({name});
    expect(task.title, path).not.toContain("试点方案");
    expect(task.prompt, path).not.toMatch(/自检|\{\{|[：:]$/);
    expect(task.prompt.length, path).toBeGreaterThanOrEqual(150);
    expect(task.prompt, path).toContain("\n\n");
  }
});

it("自定义角色保留专业背景并补全短提示", () => {
  const agent = {name: "展会策划", description: "负责展位动线与现场接待"};
  expect(taskForAgent(agent).prompt).toContain("展位动线");
  const quick = {title: "布置展台", prompt: "请根据以下资料布置展台："};
  const task = taskForAgent({...agent, quick_prompts: [quick]});
  expect(task.prompt).toContain("布置展台");
  expect(task.prompt).toContain("虚构样例");
});

it("内置快捷提示补齐输入和交付要求", () => {
  const {experts} = JSON.parse(readFileSync(join(library, "experts.json"), "utf8"));
  const agents = Object.values(experts).filter((agent) => agent.quick_prompts?.length);
  expect(agents.length).toBeGreaterThanOrEqual(31);
  for (const agent of agents) {
    for (const quick of agent.quick_prompts) {
      expect(quick.prompt.length, quick.title).toBeGreaterThanOrEqual(120);
      expect(quick.prompt.length, quick.title).toBeLessThanOrEqual(500);
      expect(quick.prompt, quick.title).toContain("\n\n");
    }
    const {title, prompt} = taskForAgent({...agent, name: agent.name || agent.quick_prompts[0].title});
    expect(prompt, title).not.toMatch(/\{\{|[：:]$/);
    expect(prompt.length, title).toBeGreaterThanOrEqual(120);
  }
});
