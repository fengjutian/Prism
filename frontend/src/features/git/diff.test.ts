import {describe, expect, it} from "vitest";
import {flattenDiff, parseUnifiedDiff} from "./diff";

const MODIFY = `diff --git a/app/router.py b/app/router.py
index 1111111..2222222 100644
--- a/app/router.py
+++ b/app/router.py
@@ -12,4 +12,5 @@ def routes():
     include_router(a)
-    include_router(b)
+    include_router(b)
+    include_router(c)
     return app
`;

describe("parseUnifiedDiff", () => {
  it("切出改动行并维护新旧行号", () => {
    const {hunks} = parseUnifiedDiff(MODIFY);
    expect(hunks).toHaveLength(1);
    expect(hunks[0].header).toContain("@@ -12,4 +12,5 @@");
    expect(hunks[0].lines.map((line) => line.kind)).toEqual(["context", "del", "add", "add", "context"]);
    expect(hunks[0].lines[0]).toMatchObject({old: 12, new: 12, text: "    include_router(a)"});
    expect(hunks[0].lines[1]).toMatchObject({old: 13, new: null});
    expect(hunks[0].lines[2]).toMatchObject({old: null, new: 13});
    expect(hunks[0].lines[3]).toMatchObject({old: null, new: 14});
    expect(hunks[0].lines[4]).toMatchObject({old: 14, new: 15});
  });

  it("新文件的 hunk 旧行号从 0 开始且不占号", () => {
    const raw = `diff --git a/new.ts b/new.ts
new file mode 100644
--- /dev/null
+++ b/new.ts
@@ -0,0 +1,2 @@
+export const a = 1;
+export const b = 2;
`;
    const {hunks} = parseUnifiedDiff(raw);
    expect(hunks[0].lines.every((line) => line.old === null)).toBe(true);
    expect(hunks[0].lines.map((line) => line.new)).toEqual([1, 2]);
  });

  it("保留 \\ No newline 提示，不把它当成内容行", () => {
    const raw = `diff --git a/a.txt b/a.txt
--- a/a.txt
+++ b/a.txt
@@ -1 +1 @@
-old
\\ No newline at end of file
+new
`;
    const lines = parseUnifiedDiff(raw).hunks[0].lines;
    expect(lines.map((line) => line.kind)).toEqual(["del", "note", "add"]);
    expect(lines[1].text).toContain("No newline");
  });

  it("二进制差异没有 hunk", () => {
    const raw = `diff --git a/logo.png b/logo.png
index 1111111..2222222 100644
Binary files a/logo.png and b/logo.png differ
`;
    const parsed = parseUnifiedDiff(raw);
    expect(parsed.binary).toBe(true);
    expect(parsed.hunks).toHaveLength(0);
  });

  it("多个文件时后面那段的文件头不会被算进上一个 hunk", () => {
    const raw = `${MODIFY}diff --git a/b.txt b/b.txt
index 3333333..4444444 100644
--- a/b.txt
+++ b/b.txt
@@ -1 +1 @@
-x
+y
`;
    const {hunks} = parseUnifiedDiff(raw);
    expect(hunks).toHaveLength(2);
    expect(hunks[1].lines.map((line) => line.kind)).toEqual(["del", "add"]);
  });
});

describe("flattenDiff", () => {
  it("hunk 头排在该段内容前面", () => {
    const rows = flattenDiff(parseUnifiedDiff(MODIFY));
    expect(rows[0]).toMatchObject({kind: "hunk"});
    expect(rows[1]).toMatchObject({kind: "context"});
    expect(rows).toHaveLength(6);
  });
});
