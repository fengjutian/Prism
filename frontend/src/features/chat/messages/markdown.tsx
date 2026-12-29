import {RichMarkdown, parseMarkdown, safeUrl} from "@prism/ui";
import {memo} from "react";
import {api, downloadArtifact} from "../../../api";
import {usePreferences} from "../../../preferences/Preferences";
import {useUi} from "../../../stores/ui";
import {useWordDownload} from "./useWordDownload";

export {parseMarkdown, safeUrl};
export type {MarkdownAlign, MarkdownBlock, MarkdownListItem} from "@prism/ui";

/** Resolve protected downloads through the configured API, never the WebView origin. */
export const Markdown = memo(function Markdown({content}: {content: string}) {
  const downloadWord = useWordDownload();
  const {t} = usePreferences();
  async function saveArtifact(id: string) {
    const ui = useUi.getState();
    ui.setNotice(t("正在下载文件…"));
    try {
      const artifact = await api.artifact(id);
      const filename = artifact.path.split(/[\\/]/).pop() || id;
      const saved = await downloadArtifact(id, filename);
      ui.setNotice(
        saved === null ? t("已取消") : saved ? t("已保存至 {0}", saved) : t("已开始下载 {0}", filename),
      );
    } catch (error) {
      ui.clearNotice();
      const reason = error instanceof Error ? error.message : typeof error === "string" ? error : "";
      ui.setError([t("文件下载失败，请稍后重试。"), reason].filter(Boolean).join(" · "));
    }
  }
  return (
    <RichMarkdown
      content={content}
      onArtifactDownload={saveArtifact}
      onWordDownload={(conversationId, messageId) => void downloadWord(conversationId, messageId)}
    />
  );
});
