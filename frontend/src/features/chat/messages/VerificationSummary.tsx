import {Collapsible, CollapsibleContent, CollapsibleTrigger} from "@prism/ui";
import type {Message} from "../../../types";
import {usePreferences} from "../../../preferences/Preferences";

export function VerificationSummary({value}: {value: NonNullable<Message["verification"]>}) {
  const {t} = usePreferences();
  const names: Record<string, string> = {
    verified: t("证据核验通过"),
    corrected: t("已纠正并通过核验"),
    missing_evidence: t("证据不足，已拒答"),
    unavailable: t("核验异常，已拒答"),
    rejected: t("核验未通过，已拒答"),
    redacted: t("内容已脱敏"),
    stale: t("证据已失效，已拒答"),
  };
  return (
    <Collapsible className="reasoning-block">
      <CollapsibleTrigger>
        {names[value.outcome] ?? t("核验详情")} · {value.risk}
      </CollapsibleTrigger>
      <CollapsibleContent>
        <div className="reasoning-body">
          <div>
            {value.outcome === "verified" || value.outcome === "corrected"
              ? t("证据支持充分，仍需留意来源是否准确。")
              : value.outcome === "redacted"
                ? t("脱敏后无法评估证据支持度。")
                : t("证据可信度不足，请核对原始资料。")}
          </div>
          {t("核验轮数")} {value.attempts}
          {value.checked > 0 && (
            <>
              {" "}
              · {t("末轮获支持的声明")} {value.supported}/{value.checked}
            </>
          )}
          {value.sources.length > 0 && (
            <>
              {" "}
              · {t("依据")} {value.sources.join(", ")}
            </>
          )}
        </div>
      </CollapsibleContent>
    </Collapsible>
  );
}
