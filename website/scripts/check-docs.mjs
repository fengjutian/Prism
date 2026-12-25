import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs';
import { extname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = resolve(fileURLToPath(new URL('..', import.meta.url)));
const errors = [];
const warnings = [];

function read(path) {
  return readFileSync(join(root, path), 'utf8');
}

function hasActive(content, slug) {
  return content.includes(`active="${slug}"`) || content.includes(`active='${slug}'`);
}

function checkSections(content, file) {
  const block = content.match(/const sections = \[([\s\S]*?)\];/);
  if (!block) return;
  const ids = [...block[1].matchAll(/id:\s*['"]([^'"]+)['"]/g)].map((match) => match[1]);
  for (const id of ids) {
    if (!content.includes(`id="${id}"`) && !content.includes(`id='${id}'`)) {
      errors.push(`${file}: section "${id}" is listed for the sidebar but not rendered`);
    }
  }
}

const registry = JSON.parse(read('src/docs.json'));
const groupIds = new Set(registry.groups.map((group) => group.id));
const slugs = new Set();

for (const doc of registry.docs) {
  if (slugs.has(doc.slug)) errors.push(`src/docs.json: duplicate slug "${doc.slug}"`);
  slugs.add(doc.slug);
  if (!groupIds.has(doc.group)) errors.push(`src/docs.json: "${doc.slug}" uses unknown group "${doc.group}"`);

  const zhPath = `src/pages/docs/${doc.slug}.astro`;
  const enPath = `src/pages/en/docs/${doc.slug}.astro`;
  for (const [file, lang] of [[zhPath, 'zh'], [enPath, 'en']]) {
    if (!existsSync(join(root, file))) {
      errors.push(`${file}: missing page for registry slug "${doc.slug}"`);
      continue;
    }
    const content = read(file);
    if (!hasActive(content, doc.slug)) errors.push(`${file}: active="${doc.slug}" is missing`);
    if (!content.includes(`lang="${lang}"`)) errors.push(`${file}: lang="${lang}" is missing`);
    if (!content.includes('source=')) warnings.push(`${file}: no source link`);
    checkSections(content, file);
  }
}

const guideFile = 'src/guides.ts';
if (existsSync(join(root, guideFile))) {
  const guideSlugs = [...read(guideFile).matchAll(/slug:\s*['"]([^'"]+)['"]/g)].map((match) => match[1]);
  for (const slug of guideSlugs) {
    if (!existsSync(join(root, `src/pages/docs/[guide].astro`)) || !existsSync(join(root, `src/pages/en/docs/[guide].astro`))) {
      errors.push(`guide "${slug}" has no bilingual route component`);
    }
  }
  if (new Set(guideSlugs).size !== guideSlugs.length) errors.push('src/guides.ts: duplicate guide slug');
}

const dist = join(root, 'dist');
const htmlFiles = [];

function walk(dir) {
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) walk(path);
    else if (entry.name.endsWith('.html')) htmlFiles.push(path);
  }
}

if (existsSync(dist)) {
  walk(dist);
  const missing = new Map();
  for (const file of htmlFiles) {
    const html = readFileSync(file, 'utf8');
    for (const match of html.matchAll(/href="([^"]+)"/g)) {
      const href = match[1];
      if (!href || href.startsWith('#') || href.startsWith('//')) continue;
      if (/^(https?:|mailto:|tel:|javascript:)/.test(href)) continue;
      if (href.startsWith('/pagefind/')) continue;
      const pathname = decodeURIComponent(href.split('#')[0].split('?')[0]);
      if (!pathname.startsWith('/')) continue;
      const target = pathname === '/' ? '/index.html' : pathname;
      const absolute = join(dist, target);
      const exists =
        (existsSync(absolute) && statSync(absolute).isFile()) ||
        (!extname(target) && existsSync(join(absolute, 'index.html')));
      if (!exists) {
        if (!missing.has(href)) missing.set(href, file);
      }
    }
  }
  for (const [href, file] of missing) {
    errors.push(`broken internal link ${href} in ${file.slice(dist.length + 1)}`);
  }
} else {
  warnings.push('dist/ not found; skipped internal link check (run npm run build first)');
}

for (const warning of warnings) console.warn(`docs warning: ${warning}`);
if (errors.length) {
  for (const error of errors) console.error(`docs error: ${error}`);
  console.error(`\n${errors.length} documentation check(s) failed.`);
  process.exit(1);
}

console.log(
  `docs check passed: ${registry.docs.length} deep dives in ${registry.groups.length} groups` +
    (existsSync(dist) ? `, ${htmlFiles.length} built pages checked` : ''),
);
