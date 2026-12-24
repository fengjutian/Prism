import {Button, Disclosure, DisclosureSummary} from "@prism/ui";
import type {RunEvent} from "../../types";

import {translatorFor} from "../../preferences/translator";
function record(value: unknown) {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}
function amount(value: unknown) {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0 ? value : "—";
}

export function MemoryInspector({
  events,
  en,
  jump,
}: {
  events: RunEvent[];
  en: boolean;
  jump: (index: number) => void;
}) {
  const index = events.findIndex((event) => event.type === "run.started");
  if (index < 0) return null;
  const event = events[index];
  const trace = record(event.payload.memory_trace);
  const context = record(event.payload.context);
  const chars = context.system_parts_known === true ? amount(context.memory_chars) : "—";
  const t = translatorFor(en ? "en" : "zh-CN");
  const states = {
    private: t("本轮跳过记忆检索"),
    disabled: t("长期记忆已关闭"),
    unavailable: t("记忆库不可用"),
    error: t("检索异常，已跳过"),
    empty: t("没有可注入的资料"),
    blocked: t("安全检查已拦截"),
    filtered: t("检查后无可用内容"),
    budget: t("上下文预算不足，未加入"),
    included: t("已加入初始上下文"),
    unknown: t("检索过程未知"),
  } as const;
  const stages = [
    ["candidates", t("候选")],
    ["excluded", t("策略排除")],
    ["limited", t("超出数量限制")],
    ["selected", t("检查前入选")],
  ] as const;

  const status =
    typeof trace.status === "string" && Object.hasOwn(states, trace.status)
      ? (trace.status as keyof typeof states)
      : "unknown";
  if (status === "unknown" && chars === "—") return null;

  return (
    <Disclosure>
      <DisclosureSummary>{t("记忆透视镜 · {0}", states[status])}</DisclosureSummary>
      {amount(trace.candidates) !== "—" && (
        <dl style={{display: "grid", gridTemplateColumns: "1fr auto", gap: 4}}>
          {stages.map(([key, label]) => (
            <div key={key} style={{display: "contents"}}>
              <dt>{label}</dt>
              <dd>{amount(trace[key])}</dd>
            </div>
          ))}
        </dl>
      )}
      {typeof trace.manual === "boolean" && (
        <div>{trace.manual ? t("含人工资料或指令") : t("无人工资料或指令")}</div>
      )}
      <div className="chat-tools-nav">
        <strong>{t("初始记忆字符数 · {0}", chars)}</strong>
        <Button size="small" onClick={() => jump(index)}>
          {t("回放 #{0}", event.seq)}
        </Button>
      </div>
      <small>{t("回答引用未知。仅凭初始上下文无法确认模型是否使用了记忆。")}</small>
    </Disclosure>
  );
}
