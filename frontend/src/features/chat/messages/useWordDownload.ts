import {downloadMessageWord} from "../../../api";
import {usePreferences} from "../../../preferences/Preferences";
import {useUi} from "../../../stores/ui";

export function useWordDownload() {
  const {t} = usePreferences();
  return async (conversationId: string, messageId: string): Promise<boolean> => {
    const ui = useUi.getState();
    try {
      ui.setNotice(t("正在导出…"));
      const saved = await downloadMessageWord(conversationId, messageId);
      if (saved === null) {
        ui.setNotice(t("已取消"));
        return false;
      }
      ui.setNotice(saved ? `${t("已保存")} · ${saved}` : t("Word 文档已开始下载"));
      return true;
    } catch (error) {
      ui.clearNotice();
      const reason = error instanceof Error ? error.message : typeof error === "string" ? error : "";
      ui.setError([t("Word 文档下载失败"), reason].filter(Boolean).join(" · "));
      return false;
    }
  };
}
