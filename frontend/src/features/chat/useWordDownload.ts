import {downloadMessageWord} from "../../api";
import {usePreferences} from "../../preferences/Preferences";
import {useUi} from "../../stores/ui";

export function useWordDownload() {
  const {t} = usePreferences();
  return async (conversationId: string, messageId: string): Promise<boolean> => {
    const ui = useUi.getState();
    try {
      await downloadMessageWord(conversationId, messageId);
      ui.setNotice(t("Word 文档已开始下载"));
      return true;
    } catch (error) {
      const reason = error instanceof Error ? error.message : "";
      ui.setError([t("Word 文档下载失败"), reason].filter(Boolean).join(" · "));
      return false;
    }
  };
}
