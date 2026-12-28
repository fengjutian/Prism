function key(owner: string, id: string) {
  return "prism:reading:" + JSON.stringify([owner, id]);
}
export function readPosition(owner: string | undefined, id: string) {
  if (!owner) return;
  try {
    const raw = localStorage.getItem(key(owner, id));
    if (raw === "end") return Infinity;
    if (raw !== null && Number.isFinite(Number(raw))) return Math.max(0, Number(raw));
  } catch {}
}
export function storePosition(owner: string | undefined, id: string, top: number) {
  if (!owner) return;
  try {
    localStorage.setItem(key(owner, id), top === Infinity ? "end" : String(top));
  } catch {}
}
