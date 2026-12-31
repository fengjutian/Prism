import {expect, it} from "vitest";
import {english} from "../english";
import {translatorFor} from "../translator";

it("resolves every English entry and keeps the original Chinese key", () => {
  const en = translatorFor("en");
  const zh = translatorFor("zh-CN");
  for (const [key, value] of english) {
    expect(en(key), key).toBe(value);
    expect(zh(key), key).toBe(key);
  }
});

it("can reorder tool catalog and agent names without changing their values", () => {
  const key = "将用目录 {0} 覆盖 Agent {1} 的工具绑定。继续？";
  expect(translatorFor("en")(key, "Support", "Alice")).toBe(
    "Replace the tool bindings of agent Alice with catalog Support?",
  );
});
