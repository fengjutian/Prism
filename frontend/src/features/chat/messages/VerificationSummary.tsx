import {Collapsible, CollapsibleContent, CollapsibleTrigger} from "@prism/ui";
import type {Message} from "../../../types";
import {usePreferences} from "../../../preferences/Preferences";

export function VerificationSummary({value}: {value: NonNullable<Message["verification"]>}) {
  const {language} = usePreferences();
  const en = language === "en";
  const names: Record<string, string> = {
    verified: en ? "Evidence verified" : "证据核验通过",
    corrected: en ? "Corrected and verified" : "已纠正并通过核验",
    missing_evidence: en ? "Insufficient evidence" : "证据不足，已拒答",
    unavailable: en ? "Verification unavailable" : "核验异常，已拒答",
    rejected: en ? "Verification failed" : "核验未通过，已拒答",
    redacted: en ? "Output redacted" : "内容已脱敏",
  };
  return (
    <Collapsible className="reasoning-block">
      <CollapsibleTrigger>
        {names[value.outcome] ?? (en ? "Verification" : "核验详情")} · {value.risk}
      </CollapsibleTrigger>
      <CollapsibleContent>
        <div className="reasoning-body">
          {en ? "Review rounds" : "核验轮数"} {value.attempts}
          {value.checked > 0 && (
            <>
              {" "}
              · {en ? "Supported in last review" : "末轮获支持的声明"} {value.supported}/{value.checked}
            </>
          )}
          {value.sources.length > 0 && (
            <>
              {" "}
              · {en ? "Evidence" : "依据"} {value.sources.join(", ")}
            </>
          )}
        </div>
      </CollapsibleContent>
    </Collapsible>
  );
}
