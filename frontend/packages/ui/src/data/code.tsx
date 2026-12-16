import type {ReactNode, TableHTMLAttributes} from "react";
import {CopyButton} from "../form/copyButton";
import {cx} from "../internal/cx";

export function CodeBlock({
  children,
  language,
  copyable = true,
  className,
}: {
  children: string;
  language?: string;
  copyable?: boolean;
  className?: string;
}) {
  return (
    <figure className={cx("ui-code-block", className)}>
      <figcaption>
        {language && <span>{language}</span>}
        {copyable && <CopyButton value={children} />}
      </figcaption>
      <pre>
        <code className={language ? `language-${language}` : undefined}>{children}</code>
      </pre>
    </figure>
  );
}

export function JsonViewer({
  value,
  collapsed = false,
  className,
}: {
  value: unknown;
  collapsed?: boolean;
  className?: string;
}) {
  const content = JSON.stringify(value, null, 2) ?? String(value);
  return collapsed ? (
    <details className={cx("ui-json-viewer", className)}>
      <summary>JSON</summary>
      <CodeBlock language="json">{content}</CodeBlock>
    </details>
  ) : (
    <CodeBlock language="json" className={className}>
      {content}
    </CodeBlock>
  );
}

export type DiffLine = {
  kind: "add" | "remove" | "context";
  content: ReactNode;
  oldLine?: number;
  newLine?: number;
};
export function DiffViewer({
  lines,
  className,
  ...props
}: {lines: DiffLine[]; className?: string} & TableHTMLAttributes<HTMLTableElement>) {
  return (
    <table {...props} className={cx("ui-diff-viewer", className)}>
      <tbody>
        {lines.map((line) => (
          <tr
            className={`ui-diff-line is-${line.kind}`}
            key={`${line.oldLine ?? ""}-${line.newLine ?? ""}-${String(line.content)}`}
          >
            <td>{line.oldLine}</td>
            <td>{line.newLine}</td>
            <td>
              <code>
                {line.kind === "add" ? "+" : line.kind === "remove" ? "-" : " "}
                {line.content}
              </code>
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
