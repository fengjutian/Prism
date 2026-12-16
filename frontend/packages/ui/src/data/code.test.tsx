import {renderToStaticMarkup} from "react-dom/server";
import {describe, expect, it} from "vitest";
import {CodeBlock, DiffViewer, JsonViewer} from "./code";

describe("code presentation components", () => {
  it("renders code and JSON safely", () => {
    expect(renderToStaticMarkup(<CodeBlock copyable={false}>{"<script>"}</CodeBlock>)).toContain(
      "&lt;script&gt;",
    );
    expect(renderToStaticMarkup(<JsonViewer value={{ok: true}} />)).toContain("&quot;ok&quot;");
  });
  it("renders semantic diff rows", () => {
    const html = renderToStaticMarkup(<DiffViewer lines={[{kind: "add", newLine: 1, content: "hello"}]} />);
    expect(html).toContain("<table");
    expect(html).toContain("is-add");
  });
});
