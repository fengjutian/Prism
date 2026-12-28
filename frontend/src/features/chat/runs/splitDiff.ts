export function splitDiff(diff: string) {
  const rows: {left: string; right: string; kind: string}[] = [];
  let removed: string[] = [],
    added: string[] = [];
  function flush() {
    for (let i = 0; i < Math.max(removed.length, added.length); i++)
      rows.push({left: removed[i] ?? "", right: added[i] ?? "", kind: "change"});
    removed = [];
    added = [];
  }
  for (const line of diff.split("\n").slice(2)) {
    if (line.startsWith("-")) removed.push(line);
    else if (line.startsWith("+")) added.push(line);
    else {
      flush();
      rows.push({left: line, right: line, kind: line.startsWith("@@") ? "hunk" : "same"});
    }
  }
  flush();
  return rows;
}
