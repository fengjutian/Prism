import {Button} from "@prism/ui";
import {useEffect, useRef, useState} from "react";
import {usePreferences} from "../../../preferences/Preferences";
import type {Batch} from "./evalTrends";
import {regressionCount} from "./regressionDraft";

export function RegressionAlerts({reports}: {reports: Batch[]}) {
  const {t} = usePreferences();
  const [state, setState] = useState<"off" | "asking" | "on" | "error">("off");
  const seen = useRef(new Set<string>());
  async function enable() {
    setState("asking");
    try {
      if ((await Notification.requestPermission()) !== "granted") {
        setState("error");
        return;
      }
      seen.current = new Set(reports.map((r) => r.id));
      setState("on");
    } catch {
      setState("error");
    }
  }
  useEffect(() => {
    if (state !== "on") return;
    for (const [index, report] of reports.entries()) {
      if (seen.current.has(report.id)) continue;
      seen.current.add(report.id);
      const previous = reports[index + 1];
      if (!previous) continue;
      const count = regressionCount(report, previous);
      if (!count) continue;
      try {
        const alert = new Notification(t("评测退化提醒"), {
          body: t("新增失败 {0} 项", count),
          tag: "eval-" + report.id,
        });
        alert.onerror = () => setState("error");
      } catch {
        setState("error");
        return;
      }
    }
  }, [reports, state, t]);
  return (
    <div className="eval-actions">
      <Button
        disabled={state === "asking"}
        onClick={() => (state === "on" ? setState("off") : void enable())}
      >
        {state === "on" ? t("关闭退化通知") : t("开启退化通知")}
      </Button>
      <small>{t("仅在本页监测当前套件和 Agent，按相邻完整批次提醒。")}</small>
      {state === "error" && <small role="alert">{t("通知不可用，请检查浏览器支持和站点权限。")}</small>}
    </div>
  );
}
