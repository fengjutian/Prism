import {Presentation} from "lucide-react";
import {useEffect, useState} from "react";
import {usePreferences} from "../../../preferences/Preferences";
import "./PPTPreviewLoading.css";

export function PPTPreviewLoading({stage}: {stage: "fetch" | "open" | "overview"}) {
  const {t} = usePreferences();
  const [seconds, setSeconds] = useState(0);
  useEffect(() => {
    const start = Date.now();
    const timer = window.setInterval(() => setSeconds(Math.floor((Date.now() - start) / 1000)), 1000);
    return () => window.clearInterval(timer);
  }, []);
  return (
    <div className="ppt-preview-loading">
      <div className="ppt-preview-sheet" aria-hidden="true">
        <Presentation size={32} />
        <span />
        <span />
        <span />
      </div>
      <div role="status">
        <strong>
          {stage === "fetch"
            ? t("正在准备 PPT 预览…")
            : stage === "open"
              ? t("正在打开演示文稿…")
              : t("正在加载幻灯片缩略图…")}
        </strong>
        {seconds >= 10 && <small>{t("预览仍在处理中，请稍候。")}</small>}
      </div>
      <small role="timer">{t("已用时 {0} 秒", seconds)}</small>
    </div>
  );
}
