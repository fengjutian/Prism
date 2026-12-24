import {Button, Checkbox, Disclosure, DisclosureSummary, Input, Modal, Tag} from "@prism/ui";
import {useEffect, useState} from "react";
import {request} from "../../api";
import {usePreferences} from "../../preferences/Preferences";

type Rule = {enabled: boolean; threshold: number; webhook: boolean};
type History = Rule & {
  editable: boolean;
  configured: boolean;
  muted_until: string | null;
  events: {
    job_id: string;
    created_at: string;
    reason: string;
    delivery: string;
    threshold: number;
    passed: number;
    total: number;
  }[];
};

export function EvaluationAlerts({suite, agent}: {suite: string; agent: string}) {
  const {t, language} = usePreferences();
  const path = `/evaluations/alerts/${encodeURIComponent(suite)}/${encodeURIComponent(agent)}`;
  const [data, setData] = useState<History>();
  const [draft, edit] = useState<Rule>();
  const [busy, saving] = useState(false);
  const [offline, fail] = useState(false);
  const [error, warn] = useState(false);
  useEffect(() => {
    if (busy) return;
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        const result = await request<History>(path);
        if (active) {
          setData(result);
          fail(false);
        }
      } catch {
        if (active) {
          fail(true);
          setData(undefined);
          edit(undefined);
        }
      } finally {
        if (active) timer = setTimeout(poll, 15000);
      }
    }
    void poll();
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [path, busy]);
  async function save(rule: Rule, silence = "keep") {
    if (busy) return;
    saving(true);
    warn(false);
    try {
      const {enabled, threshold, webhook} = rule;
      setData(
        await request<History>(path, {
          method: "PUT",
          body: JSON.stringify({enabled, threshold, webhook, silence}),
        }),
      );
      edit(undefined);
    } catch {
      warn(true);
    } finally {
      saving(false);
    }
  }
  const statuses: Record<string, string> = {
    local: t("仅站内"),
    muted: t("已静默"),
    pending: t("等待投递"),
    sending: t("投递中"),
    sent: t("已投递"),
    failed: t("投递失败"),
  };
  if (!data) return offline ? <small role="alert">{t("告警记录暂不可用，请检查访问权限。")}</small> : null;
  const valid =
    !!draft && Number.isInteger(draft.threshold) && draft.threshold >= 1 && draft.threshold <= 100;
  const failure = t("告警设置保存失败，请检查管理员权限和 Webhook 配置。");
  return (
    <section className="eval-stack" style={{overflowWrap: "anywhere"}}>
      <div className="eval-actions">
        <strong>{t("服务端告警中心")}</strong>
        <Tag color={data.enabled ? "blue" : "default"}>
          {data.enabled ? t("低于 {0}% 或执行异常", data.threshold) : t("告警已关闭")}
        </Tag>
        {data.enabled && data.muted_until && (
          <span>{t("静默至 {0}", new Date(data.muted_until).toLocaleString(language))}</span>
        )}
        {data.editable && (
          <>
            <Button
              disabled={busy}
              onClick={() => {
                warn(false);
                edit({
                  enabled: data.enabled,
                  threshold: data.threshold,
                  webhook: data.configured && data.webhook,
                });
              }}
            >
              {t("配置告警")}
            </Button>
            {data.enabled && (
              <Button disabled={busy} onClick={() => void save(data, data.muted_until ? "resume" : "hour")}>
                {data.muted_until ? t("解除静默") : t("静默一小时")}
              </Button>
            )}
          </>
        )}
      </div>
      {error && !draft && <small role="alert">{failure}</small>}
      {draft && (
        <Modal
          open
          title={t("配置告警")}
          okText={t("保存")}
          cancelText={t("取消")}
          confirmLoading={busy}
          onCancel={() => {
            if (!busy) {
              warn(false);
              edit(undefined);
            }
          }}
          onOk={() => {
            if (valid) void save(draft);
          }}
        >
          <div className="eval-stack">
            <Checkbox checked={draft.enabled} onChange={(e) => edit({...draft, enabled: e.target.checked})}>
              {t("为当前套件和 Agent 开启服务端告警")}
            </Checkbox>
            <span>{t("告警通过率下限（1–100%），独立于质量门禁")}</span>
            <Input
              aria-label={t("告警通过率下限")}
              value={String(draft.threshold || "")}
              onChange={(e) => {
                if (/^\d{0,3}$/.test(e.target.value)) edit({...draft, threshold: Number(e.target.value)});
              }}
            />
            {!valid && <small role="alert">{t("请输入 1 到 100 的整数。")}</small>}
            <Checkbox
              disabled={!data.configured}
              checked={draft.webhook}
              onChange={(e) => edit({...draft, webhook: e.target.checked})}
            >
              {t("向租户 Webhook 发送批次标识与统计")}
            </Checkbox>
            {!data.configured && <small>{t("服务端未配置租户 Webhook，仍可记录站内告警。")}</small>}
            {error && <small role="alert">{failure}</small>}
          </div>
        </Modal>
      )}
      <Disclosure>
        <DisclosureSummary>
          {t("最近告警（最多 30 条）")} · {data.events.length}
        </DisclosureSummary>
        {data.events.length === 0 && <small>{t("暂无告警记录")}</small>}
        {data.events.map((e) => (
          <div key={e.job_id}>
            <Tag color={e.delivery === "failed" ? "red" : "blue"}>{statuses[e.delivery] ?? e.delivery}</Tag>{" "}
            {new Date(e.created_at).toLocaleString(language)} ·{" "}
            {e.reason === "timeout"
              ? t("批次超时")
              : e.reason === "execution"
                ? t("执行异常")
                : t("低于告警阈值")}{" "}
            · {t("通过 {0} / {1} · 门槛 {2}%", e.passed, e.total, e.threshold)} · <code>{e.job_id}</code>
          </div>
        ))}
      </Disclosure>
    </section>
  );
}
