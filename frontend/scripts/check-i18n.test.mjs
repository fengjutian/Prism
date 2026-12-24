import assert from "node:assert/strict";
import {spawnSync} from "node:child_process";
import {mkdirSync, mkdtempSync, rmSync, writeFileSync} from "node:fs";
import {tmpdir} from "node:os";
import {join} from "node:path";
import test from "node:test";
import {fileURLToPath} from "node:url";

test("existing gaps are allowed but fixing one cannot hide another", (context) => {
  const root = mkdtempSync(join(tmpdir(), "i18n-test-"));
  context.after(() => rmSync(root, {recursive: true, force: true}));
  function fixture(dir, code, value) {
    mkdirSync(join(dir, "src/preferences"), {recursive: true});
    writeFileSync(
      join(dir, "src/preferences/english.ts"),
      'export const english = new Map([["第{0}页", "' + value + '"]]);',
    );
    writeFileSync(join(dir, "src/Page.tsx"), code);
  }
  function check() {
    return spawnSync(process.execPath, [fileURLToPath(new URL("./check-i18n.mjs", import.meta.url))], {
      cwd: root,
      env: {...process.env, I18N_BASE_DIR: root},
      encoding: "utf8",
    });
  }
  fixture(join(root, "frontend"), 't("以前的遗漏")', "Page {0}");
  fixture(root, 't("以前的遗漏"); tr("第{0}页", 1)', "Page {0}");
  const clean = check();
  assert.equal(clean.status, 0, clean.stderr);
  fixture(
    root,
    'tr("新遗漏"); const view = <div title="标题">问候{en ? "Next" : "下一页"}</div>',
    "Page {1}",
  );
  const result = check();
  assert.equal(result.status, 1);
  for (const text of ["新遗漏", "标题", "问候", "下一页", "第{0}页"])
    assert.ok(result.stderr.includes(text), result.stderr);
});
