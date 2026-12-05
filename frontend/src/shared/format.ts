export function shortId(id: string): string {
  return id.length > 14 ? `${id.slice(0, 14)}…` : id;
}

export function time(iso: string, locale: string): string {
  return new Date(iso).toLocaleString(locale);
}
