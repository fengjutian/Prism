import {FileText} from "lucide-react";
import {useEffect, useState} from "react";
import {usePreferences} from "../../../../preferences/Preferences";

export function WordPreviewLoading({
  stage,
  excerpt,
}: {
  stage: "fetch" | "parse" | "fallback";
  excerpt?: string;
}) {
  const {t} = usePreferences();
  const [seconds, setSeconds] = useState(0);
  useEffect(() => {
    const start = Date.now();
    const timer = window.setInterval(() => setSeconds(Math.floor((Date.now() - start) / 1000)), 1000);
    return () => window.clearInterval(timer);
  }, []);
  const label =
    stage === "parse"
      ? t("正在解析 PDF…")
      : stage === "fallback"
        ? t("正在切换到浏览器预览…")
        : excerpt
          ? t("正在生成分页预览…")
          : t("正在加载分页预览…");
  const hint =
    seconds >= 10
      ? excerpt
        ? t("分页仍在处理中，可继续阅读下方正文。")
        : t("预览仍在处理中，请稍候。")
      : excerpt
        ? t("可先阅读正文，分页完成后将自动切换。")
        : null;
  return (
    <div className="ws-sheet ws-wait">
      <div className="ws-excerpt">
        <div className="ws-preview-status">
          <span className="ws-scan" aria-hidden="true">
            <FileText size={19} />
          </span>
          <div role="status">
            <strong>{label}</strong>
            {hint && <small>{hint}</small>}
          </div>
          <span role="timer">{t("已用时 {0} 秒", seconds)}</span>
        </div>
        {excerpt ? (
          <p>{excerpt}</p>
        ) : (
          <div className="ws-placeholder" aria-hidden="true">
            <div />
          </div>
        )}
      </div>
    </div>
  );
}
