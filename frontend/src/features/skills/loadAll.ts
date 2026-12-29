import type {Page} from "../../types";

const PAGE_SIZE = 100;

export async function loadAll<T>(fetch: (offset: number, limit: number) => Promise<Page<T>>): Promise<T[]> {
  const items: T[] = [];
  while (true) {
    const page = await fetch(items.length, PAGE_SIZE);
    items.push(...page.items);
    if (!page.items.length || items.length >= page.total) return items;
  }
}
