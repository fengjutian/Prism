import assert from "node:assert/strict";
import {execFileSync} from "node:child_process";
import {readFileSync} from "node:fs";
import {fileURLToPath} from "node:url";

const cwd = fileURLToPath(new URL("..", import.meta.url));
const manifest = JSON.parse(readFileSync(new URL("../package.json", import.meta.url), "utf8"));
const npm = process.env.npm_execpath;
assert(npm, "Run this check with npm run ui:verify");
const [preview] = JSON.parse(
  execFileSync(process.execPath, [npm, "pack", "--dry-run", "--json"], {
    cwd,
    encoding: "utf8",
  }),
);
const files = new Set(preview.files.map(({path}) => path));
for (const target of [
  manifest.main,
  manifest.module,
  manifest.types,
  ...Object.values(manifest.exports).flatMap((entry) =>
    typeof entry === "string" ? [entry] : Object.values(entry),
  ),
]) {
  assert(files.has(target.replace(/^\.\//, "")), `Missing packed export: ${target}`);
}
assert([...files].every((path) => !path.startsWith("src/") && !path.startsWith("demo/")));
const ui = await import("@prism/ui");
for (const name of ["Button", "FormItem", "Select", "Table", "Modal", "Text", "Inline", "UiLocaleProvider"]) {
  assert.equal(typeof ui[name], "function", `Missing runtime export: ${name}`);
}
const css = readFileSync(new URL(import.meta.resolve("@prism/ui/style.css")), "utf8");
assert(css.includes("--accent") && css.includes(".ui-button"), "Missing tokens or component styles");
console.log(`Verified ${preview.filename} (${files.size} files)`);
