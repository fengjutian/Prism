import {parse} from "@babel/parser";
import {readFileSync, readdirSync} from "node:fs";
import {join} from "node:path";

const chinese = /\p{Script=Han}/u;
const placeholders = (text) => (text.match(/\{\d+\}/g) ?? []).sort().join();
const literal = (node) =>
  node?.type === "StringLiteral"
    ? node.value
    : node?.type === "TemplateLiteral" && !node.expressions.length
      ? node.quasis[0].value.cooked
      : "";

function walk(node, visit) {
  if (!node?.type) return;
  visit(node);
  for (const child of Object.values(node)) {
    if (Array.isArray(child)) {
      for (const item of child) walk(item, visit);
    } else if (typeof child?.type === "string") walk(child, visit);
  }
}

function scan(root) {
  const findings = new Map();
  const source = (file) =>
    parse(readFileSync(join(root, file), "utf8"), {
      sourceType: "module",
      sourceFilename: file,
      plugins: file.endsWith(".tsx") ? ["typescript", "jsx"] : ["typescript"],
    });
  const dictionary = "preferences/english.ts";
  const table = new Map();
  function report(node, reason, key) {
    const file = node.loc.filename;
    const id = JSON.stringify([file, reason, key]);
    if (!findings.has(id)) findings.set(id, []);
    findings.get(id).push(file + ":" + node.loc.start.line + " " + reason + " " + key);
  }
  walk(source(dictionary), (node) => {
    if (node.type !== "ArrayExpression" || node.elements[0]?.type === "ArrayExpression") return;
    const [key, value] = node.elements.map(literal);
    if (!key || !value?.trim() || chinese.test(value) || placeholders(key) !== placeholders(value)) {
      report(node, "Invalid translation or placeholders", key);
    }
    if (table.has(key)) report(node, "Duplicate translation", key);
    table.set(key, value);
  });
  if (!table.size) throw new Error("Cannot read English dictionary");
  function visit(node) {
    if (node.type === "CallExpression") {
      const fn = node.callee;
      const name = fn.property?.name ?? fn.name;
      const key = literal(node.arguments[0]);
      if ((name === "t" || name === "tr") && chinese.test(key) && !table.has(key))
        report(node, "Missing translation", key);
    }
    if (node.type === "ConditionalExpression") {
      const branches = [literal(node.consequent), literal(node.alternate)];
      if (
        branches.some((x) => chinese.test(x)) &&
        branches.some((x) => !chinese.test(x) && /[a-z]/i.test(x))
      ) {
        report(node, "Inline bilingual text", branches.join(" / "));
      }
    }
    if (node.type === "JSXText" && chinese.test(node.value))
      report(node, "Untranslated JSX", node.value.trim());
    if (node.type === "JSXAttribute" && chinese.test(literal(node.value)))
      report(node, "Untranslated attribute", node.value.value);
    if (node.type === "JSXExpressionContainer" && chinese.test(literal(node.expression)))
      report(node, "Untranslated JSX", literal(node.expression));
  }
  for (const path of readdirSync(root, {recursive: true})) {
    const file = path.replaceAll("\\", "/");
    if (file !== dictionary && /\.tsx?$/.test(file) && !/\.(test|spec|d)\.tsx?$/.test(file))
      walk(source(file), visit);
  }
  return findings;
}

const previous = scan(join(process.env.I18N_BASE_DIR, "frontend/src"));
const current = scan("src");
const added = [];
for (const [id, locations] of current) added.push(...locations.slice(previous.get(id)?.length ?? 0));
console.log("New frontend i18n findings:", added.length);
for (const finding of added) console.error(finding);
if (added.length) process.exitCode = 1;
