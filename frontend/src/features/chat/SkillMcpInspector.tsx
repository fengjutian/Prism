import {Button, Disclosure, DisclosureSummary} from "@prism/ui";
import {useState} from "react";
import {translatorFor} from "../../preferences/translator";
import type {RunEvent} from "../../types";

type Sample = {index: number; name: string; failed: boolean; ms: number | null; code?: string};
function names(value: unknown) {
  return new Set(
    Array.isArray(value) ? value.filter((s): s is string => typeof s === "string" && !!s.trim()) : [],
  );
}
export function summarizeCalls(calls: Sample[]) {
  const failed = calls.filter((c) => c.failed).length;
  const times = calls.flatMap((c) => (c.ms === null ? [] : [c.ms])).sort((a, b) => a - b);
  return {
    total: calls.length,
    failed,
    rate: calls.length ? Math.round((1000 * (calls.length - failed)) / calls.length) / 10 : null,
    count: times.length,
    mean: times.length ? Math.round(times.reduce((sum, n) => sum + n, 0) / times.length) : null,
    p95: times[Math.ceil(times.length * 0.95) - 1] ?? null,
  };
}

export function inspectSkillsAndMcp(events: RunEvent[]) {
  const start = events.findIndex((e) => e.type === "run.started");
  const initial = events[start]?.payload;
  const loaded = names(initial?.skills);
  const context = initial?.context as Record<string, unknown> | undefined;
  const chars =
    context?.system_parts_known === true && typeof context.skills_chars === "number"
      ? context.skills_chars
      : null;
  const mounts = new Map<string, number[]>();
  const services = new Map<string, Sample[]>();
  events.forEach(({type, payload: p}, index) => {
    if (type !== "tool.result" || (p.status !== "succeeded" && p.status !== "failed")) return;
    if (p.status === "succeeded")
      for (const name of names(p.mounted_skills)) {
        const refs = mounts.get(name) ?? [];
        refs.push(index);
        mounts.set(name, refs);
      }
    if (typeof p.mcp_service !== "string" || !p.mcp_service || typeof p.tool !== "string") return;
    const calls = services.get(p.mcp_service) ?? [];
    const ms = p.duration_ms;
    calls.push({
      index,
      name: p.tool,
      failed: p.status === "failed",
      ms: typeof ms === "number" && Number.isFinite(ms) && ms >= 0 ? ms : null,
      code: typeof p.error_code === "string" ? p.error_code : undefined,
    });
    services.set(p.mcp_service, calls);
  });
  return {start, loaded, chars, mounts, services, known: Array.isArray(initial?.skills)};
}

export function SkillMcpInspector({
  events,
  en,
  jump,
}: {
  events: RunEvent[];
  en: boolean;
  jump: (index: number) => void;
}) {
  const t = translatorFor(en ? "en" : "zh-CN");
  const [open, setOpen] = useState(false);
  const {start, loaded, chars, mounts, services, known} = inspectSkillsAndMcp(events);
  if (!known && !mounts.size && !services.size) return null;
  const replay = (index: number) => (
    <Button key={index} size="small" onClick={() => jump(index)}>
      {t("回放 #{0}", events[index].seq)}
    </Button>
  );
  function stats(calls: Sample[]) {
    const s = summarizeCalls(calls);
    return (
      <div>
        <div>{t("调用 {0} 次 · 失败 {1} 次 · 成功率 {2}%", s.total, s.failed, s.rate ?? "—")}</div>
        <small>
          {s.count
            ? t("平均 {0} ms · P95 {1} ms · {2} 个耗时样本", s.mean ?? "—", s.p95 ?? "—", s.count)
            : t("耗时未记录")}
        </small>
      </div>
    );
  }
  return (
    <Disclosure onToggle={(e) => setOpen(e.currentTarget.open)}>
      <DisclosureSummary>
        {t("技能与 MCP · 加载 {0} 项 · 已观测服务 {1} 个", known ? loaded.size : "—", services.size)}
      </DisclosureSummary>
      {open && (
        <div style={{overflowWrap: "anywhere"}}>
          {known && (
            <div className="chat-tools-nav">
              <strong>{t("技能提示占用 {0} 字符", chars ?? "—")}</strong>
              {replay(start)}
            </div>
          )}
          {Array.from(new Set([...loaded, ...mounts.keys()]), (name) => {
            const refs = mounts.get(name) ?? [];
            return (
              <div key={name} style={{marginBlock: 6}}>
                <strong>{name}</strong> · {loaded.has(name) ? t("已加载到系统提示") : t("无加载记录")}
                {refs.length > 0 && (
                  <div>
                    {t("模板挂载 {0} 次，最近一次", refs.length)} {replay(refs[refs.length - 1])}
                  </div>
                )}
              </div>
            );
          })}
          {loaded.size > 0 && <small>{t("加载记录无法证明模型遵循了技能指令。模板挂载单独计数。")}</small>}
          {!services.size && <div>{t("没有可识别的 MCP 执行记录。")}</div>}
          {Array.from(services, ([server, calls]) => {
            const tools = new Map<string, Sample[]>();
            for (const call of calls) {
              const list = tools.get(call.name) ?? [];
              list.push(call);
              tools.set(call.name, list);
            }
            return (
              <section key={server} style={{marginBlock: 10}}>
                <strong>MCP · {server}</strong>
                {stats(calls)}
                {Array.from(tools, ([name, list]) => (
                  <Disclosure key={name}>
                    <DisclosureSummary>{t("{0} · {1} 次调用", name, list.length)}</DisclosureSummary>
                    {stats(list)}
                    {list
                      .filter((c) => c.failed)
                      .map((c) => (
                        <div key={c.index}>
                          {c.code ?? t("未记录错误码")} {replay(c.index)}
                        </div>
                      ))}
                    {!list.some((c) => c.failed) && replay(list[list.length - 1].index)}
                  </Disclosure>
                ))}
              </section>
            );
          })}
          {services.size > 0 && <small>{t("仅统计已记录的 MCP 成功和失败结果。耗时包含网关处理。")}</small>}
        </div>
      )}
    </Disclosure>
  );
}
