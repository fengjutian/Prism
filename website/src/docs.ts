import data from './docs.json';

export interface DocGroup {
  id: string;
  zh: string;
  en: string;
}

export interface DocEntry {
  slug: string;
  zh: string;
  en: string;
  group: string;
  updated: string;
}

export const docGroups = data.groups as DocGroup[];
export const docs = data.docs as DocEntry[];
export const docBySlug = new Map(docs.map((doc) => [doc.slug, doc]));

export function docHref(slug: string, lang: 'zh' | 'en'): string {
  return `${lang === 'en' ? '/en' : ''}/docs/${slug}`;
}

export function docLabel(doc: DocEntry, lang: 'zh' | 'en'): string {
  return lang === 'en' ? doc.en : doc.zh;
}

export function docGroupLabel(group: DocGroup, lang: 'zh' | 'en'): string {
  return lang === 'en' ? group.en : group.zh;
}

export function docsInGroup(groupId: string): DocEntry[] {
  return docs.filter((doc) => doc.group === groupId);
}
