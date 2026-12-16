import {RichMarkdown, parseMarkdown, safeUrl} from "@prism/ui";
import {memo} from "react";
import {useWordDownload} from "../useWordDownload";

export {parseMarkdown, safeUrl};
export type {MarkdownAlign, MarkdownBlock, MarkdownListItem} from "@prism/ui";

/** Business adapter: Prism owns parsing/rendering; Chat only injects authenticated Word downloads. */
export const Markdown = memo(function Markdown({content}: {content: string}) {
  const downloadWord = useWordDownload();
  return (
    <RichMarkdown
      content={content}
      onWordDownload={(conversationId, messageId) => void downloadWord(conversationId, messageId)}
    />
  );
});
