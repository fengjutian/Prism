import {ExternalLink} from "lucide-react";
import {usePreferences} from "../../../preferences/Preferences";
import {parseMarkdown, type MarkdownBlock} from "./markdown";

function sourceText(block: MarkdownBlock): string {
  switch (block.kind) {
    case "heading":
    case "paragraph":
      return block.text;
    case "quote":
      return block.children.map(sourceText).join("\n");
    case "list": {
      const flatten = (items: typeof block.items): string =>
        items.map((item) => [item.text, flatten(item.children)].join("\n")).join("\n");
      return flatten(block.items);
    }
    case "table":
      return [block.head, ...block.rows].flat().join("\n");
    default:
      return "";
  }
}

export function ReplySources({content}: {content: string}) {
  const {t} = usePreferences();
  const urls = new Map<string, URL>();
  const prose = parseMarkdown(content)
    .map(sourceText)
    .join("\n")
    .replace(/(`+)[^\n]*?\1/g, "");
  for (const match of prose.matchAll(
    /https?:\/\/(?:\([^\s()]*\)|[^\s()<>"`\[\]，。；、！？（）【】《》“”])+/gi,
  )) {
    try {
      const url = new URL(match[0].replace(/[.,;!?]+$/, ""));
      if (!url.username && !url.password) urls.set(url.href, url);
    } catch {
      // Ignore malformed URLs in model output.
    }
  }
  if (!urls.size) return null;
  return (
    <details className="reply-sources">
      <summary>
        {t("原文链接")} ({urls.size})
      </summary>
      <ul>
        {[...urls.values()].map((url) => (
          <li key={url.href}>
            <a href={url.href} target="_blank" rel="noopener noreferrer nofollow" className="markdown-link">
              <ExternalLink size={13} aria-hidden="true" /> {url.href}
            </a>
          </li>
        ))}
      </ul>
    </details>
  );
}
