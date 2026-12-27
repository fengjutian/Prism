import {Alert, Button, Card, Empty, Inline, Select, Tag, Spin, Text} from "@prism/ui";
import {useEffect, useState} from "react";
import {request} from "../../client/transport";
import {usePreferences} from "../../preferences/Preferences";
import "./security.css";

export const DIRECTION_LABEL: Record<string, string> = {
  input: "输入",
  output: "输出",
  tool_result: "工具结果",
  tool_args: "工具参数",
  knowledge: "知识片段",
  attachment: "附件",
  memory: "记忆召回",
  mem_write: "记忆写入",
  summary: "历史摘要",
  task_scope: "任务授权",
};

interface GuardrailStats {
  days: number;
  total: number;
  risk: {high: number; medium: number; low: number};
  directions: Record<string, number>;
  injection_mode?: "enforce" | "audit" | "off";
  policies_enabled?: boolean;
  audit_enabled?: boolean;
  semantic?: {status: string; mode: string; threshold: number; margin: number};
  semantic_hits?: number;
}

export function SecurityOverview({
  active,
  showEvents,
}: {
  active: boolean;
  showEvents: (source: string, semantic?: boolean) => void;
}) {
  const {t} = usePreferences();
  const [range, setRange] = useState({days: 7});
  const [stats, setStats] = useState<GuardrailStats>();
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    if (!active) return;
    let current = true;
    setFailed(false);
    setStats(undefined);
    void request<GuardrailStats>(`/guardrails/stats?days=${range.days}`).then(
      (data) => {
        if (current) setStats(data);
      },
      () => {
        if (current) setFailed(true);
      },
    );
    return () => {
      current = false;
    };
  }, [active, range]);
  const sources = Object.entries(stats?.directions ?? {}).sort((a, b) => b[1] - a[1]);
  const mode = stats?.injection_mode;
  return (
    <section className="workspace-tabs-pane security-overview">
      <div className="security-toolbar">
        <Inline wrap>
          <Select
            value={range.days}
            onChange={(v) => setRange({days: Number(v)})}
            options={[1, 7, 30, 90].map((value) => ({value, label: t("近 {0} 天", value)}))}
          />
          <Button onClick={() => setRange({...range})}>{t("刷新")}</Button>
        </Inline>
        <Text type="secondary">{t("按规则命中次数统计，同一请求可能命中多条规则。")}</Text>
      </div>
      {failed ? (
        <Alert type="error" showIcon message={t("安全统计加载失败，请刷新重试。")} />
      ) : !stats ? (
        <p role="status" className="muted">
          <Spin size="small" /> {t("正在加载安全统计…")}
        </p>
      ) : (
        <>
          <div className="security-metrics">
            {(
              [
                ["total", "命中总数", stats.total],
                ["high", "高风险 · 拦截", stats.risk.high],
                ["medium", "中风险 · 脱敏", stats.risk.medium],
                ["low", "低风险 · 只记录", stats.risk.low],
              ] as const
            ).map(([key, label, count]) => (
              <div key={key} className="security-metric" data-level={key}>
                <span>{t(label)}</span>
                <strong>{count.toLocaleString()}</strong>
              </div>
            ))}
          </div>
          <div className="security-details">
            <Card title={t("命中来源")} size="small">
              {sources.length === 0 ? (
                <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t("所选时段内没有命中记录。")} />
              ) : (
                sources.map(([source, count]) => (
                  <div key={source} className="security-source">
                    <Button type="link" size="small" onClick={() => showEvents(source)}>
                      {t(DIRECTION_LABEL[source] ?? source)}
                    </Button>
                    <div aria-hidden="true">
                      <span style={{width: `${(100 * count) / Math.max(1, stats.total)}%`}} />
                    </div>
                    <strong>{count.toLocaleString()}</strong>
                  </div>
                ))
              )}
            </Card>
            <Card title={t("防护状态")} size="small">
              <div className="security-state">
                {t("内置注入检测")}
                <Tag color={mode === "enforce" ? "success" : "warning"}>
                  {mode ? t({enforce: "执行拦截", audit: "只记录", off: "关闭"}[mode]) : t("未知")}
                </Tag>
              </div>
              {(
                [
                  [t("自定义策略"), stats.policies_enabled],
                  [t("审计日志"), stats.audit_enabled],
                ] as const
              ).map(([label, enabled]) => (
                <div className="security-state" key={label}>
                  {label}
                  <Tag color={enabled ? "success" : "default"}>
                    {enabled === undefined ? t("未知") : t(enabled ? "启用" : "关闭")}
                  </Tag>
                </div>
              ))}
              <Text as="p" type="secondary">
                {t("防护开关由服务端配置。内置检测与自定义策略独立生效。")}
              </Text>
            </Card>
            <Card
              title={t("本地语义检测")}
              size="small"
              extra={
                <Button type="link" size="small" onClick={() => showEvents("", true)}>
                  {t("查看事件")}
                </Button>
              }
            >
              <div className="security-state">
                {t("CPU 推理")}
                <Tag color={stats.semantic?.status === "ready" ? "success" : "warning"}>
                  {t(
                    (
                      {
                        ready: "就绪",
                        off: "已关闭",
                        missing: "缺少模型文件",
                        busy: "繁忙",
                        error: "加载或推理失败",
                      } as Record<string, string>
                    )[stats.semantic?.status ?? ""] ?? "未知",
                  )}
                </Tag>
              </div>
              <div className="security-state">
                {t("生效模式")}
                <strong>
                  {t(
                    !stats.semantic
                      ? "未知"
                      : stats.semantic.status !== "ready"
                        ? "未运行"
                        : stats.semantic.mode === "enforce" && mode === "enforce"
                          ? "执行拦截"
                          : "只记录",
                  )}
                </strong>
              </div>
              <div className="security-state">
                {t("相似度阈值")}
                <strong>{stats.semantic?.threshold.toFixed(2) ?? "—"}</strong>
              </div>
              <div className="security-state">
                {t("语义命中")}
                <strong>{stats.semantic_hits?.toLocaleString() ?? "—"}</strong>
              </div>
              <Text as="p" type="secondary">
                {t("在本机处理文本。模型不可用时继续执行已启用的规则。")}
              </Text>
            </Card>
          </div>
        </>
      )}
    </section>
  );
}
