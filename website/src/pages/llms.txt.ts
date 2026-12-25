import type { APIRoute } from 'astro';
import { docGroupLabel, docGroups, docHref, docLabel, docsInGroup } from '../docs';
import { guides } from '../guides';

export const GET: APIRoute = ({ site }) => {
  const base = (site?.toString() ?? 'https://open-agent-os.netlify.app').replace(/\/$/, '');
  const lines = [
    '# Prism',
    '',
    '> Open-source agent operating system: agent runtime, model gateway, tool governance, isolated Rust executor, evaluation and observability.',
    '',
    'Prism separates the React product UI, Python orchestration and policy, and the Rust executor, with one governance chain across tool calls. Chinese documentation lives at /docs; English documentation lives at /en/docs.',
    '',
  ];

  const quickstart = `- [Quickstart](${base}/en/docs) / [快速开始](${base}/docs)`;
  for (const group of docGroups) {
    lines.push(`## ${docGroupLabel(group, 'en')}`);
    if (group.id === 'docs') lines.push(quickstart);
    for (const doc of docsInGroup(group.id)) {
      lines.push(
        `- [${docLabel(doc, 'en')}](${base}${docHref(doc.slug, 'en')}) / [${docLabel(doc, 'zh')}](${base}${docHref(doc.slug, 'zh')})`,
      );
    }
    lines.push('');
  }

  lines.push('## Guides');
  for (const guide of guides) {
    lines.push(
      `- [${guide.title[1]}](${base}/en/docs/${guide.slug}) / [${guide.title[0]}](${base}/docs/${guide.slug})`,
    );
  }
  lines.push('');

  lines.push('## Reference');
  lines.push(`- [GitHub repository](https://github.com/fengjutian/Prism)`);
  lines.push(`- [API contract](https://github.com/fengjutian/Prism/blob/main/docs/api-contract.md)`);
  lines.push(`- [Security baseline source](https://github.com/fengjutian/Prism/blob/main/docs/security.md)`);
  lines.push('');

  return new Response(lines.join('\n'), {
    headers: { 'Content-Type': 'text/plain; charset=utf-8' },
  });
};
