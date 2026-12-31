import {Button} from "@prism/ui";
import {MessageCircle, RotateCw} from "lucide-react";
import {useNavigate} from "react-router-dom";
import {usePreferences} from "../../preferences/Preferences";

import dino from "./lost-dino.svg";
import "./error-fallback.css";

export function ErrorFallback({onReset, compact = false}: {onReset: () => void; compact?: boolean}) {
  const {t} = usePreferences();
  const navigate = useNavigate();
  return (
    <div className={compact ? "workspace-page error-fallback" : "boot error-fallback"}>
      <section className="error-recovery">
        <img src={dino} width="248" height="164" alt="" />
        <div role="alert">
          <h2>{t("页面出错了")}</h2>
          <p>{t("当前页面渲染失败。可以重试，或返回对话继续使用。")}</p>
        </div>
        <div className="error-recovery-actions">
          <Button type="primary" icon={<RotateCw size={15} />} onClick={onReset}>
            {t("重试")}
          </Button>
          <Button
            icon={<MessageCircle size={15} />}
            onClick={() => {
              onReset();
              navigate("/chat");
            }}
          >
            {t("返回对话")}
          </Button>
        </div>
      </section>
    </div>
  );
}
