import {useCallback, useEffect, useState} from "react";
import {Check, ShieldOff, X} from "lucide-react";
import {Button, Card, Select} from "../../shared/ui/kit";
import {api} from "../../api";
import type {Agent, MemoryReviewItem} from "../../types";
import {usePreferences} from "../../preferences/Preferences";

/** 统一待审：事实候选（晋升/丢弃）与召回冲突（保留/暂停）在同一个列表里。 */
export function MemoryReview({
  agents,
  onError,
  onChanged,
}: {
  agents: Agent[];
  onError: (err: unknown) => void;
  onChanged: () => void;
}) {
  const {t} = usePreferences();
  const [agentId, setAgentId] = useState("");
  const [items, setItems] = useState<MemoryReviewItem[]>([]);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");

  const reload = useCallback(async (id: string) => {
    try {
      const body = await api.memoryReview(id);
      setItems(body.items);
      setError("");
    } catch (err) {
      setError(String(err));
    }
  }, []);

  useEffect(() => {
    if (!agentId) {
      setItems([]);
      return;
    }
    void reload(agentId);
  }, [agentId, reload]);

  async function decide(item: MemoryReviewItem, action: string) {
    if (busy) return;
    setBusy(item.id);
    try {
      if (item.kind === "candidate") {
        if (action === "promote") await api.promoteMemoryCandidate(agentId, item.id);
        else await api.rejectMemoryCandidate(agentId, item.id);
      } else {
        const policy = await api.memoryPolicy(agentId);
        const suppressed = policy.suppressed_ids.filter((value) => value !== item.id);
        const reviewed = policy.reviewed_ids.filter((value) => value !== item.id);
        if (action === "suppress") suppressed.push(item.id);
        else reviewed.push(item.id);
        await api.saveMemoryPolicy(agentId, {...policy, suppressed_ids: suppressed, reviewed_ids: reviewed});
      }
      await reload(agentId);
      onChanged();
    } catch (err) {
      onError(err);
    } finally {
      setBusy("");
    }
  }

  const candidates = items.filter((item) => item.kind === "candidate");
  const recalls = items.filter((item) => item.kind === "recall");

  return (
    <Card size="small" title={t("待审")}>
      <div className="memory-field">
        <span>{t("选择 Agent")}</span>
        <Select
          label={t("选择 Agent")}
          placeholder={t("请选择")}
          value={agentId}
          disabled={!agents.length}
          options={agents.map((agent) => ({value: agent.id, label: agent.name}))}
          onChange={(value) => setAgentId(String(value))}
        />
      </div>
      {error && <p role="alert">{error}</p>}
      {agentId && !items.length && <p className="muted">{t("暂无待审项。")}</p>}

      {candidates.length > 0 && (
        <>
          <h4>{t("事实候选")}</h4>
          <p className="muted">{t("晋升后成为正式记忆；丢弃只保留证据。")}</p>
          {candidates.map((item) => (
            <article key={item.id} className="memory-candidate">
              <div className="memory-candidate-head">
                <strong>{item.content}</strong>
                <span className="muted">
                  {[item.subject, item.confidence, item.importance].filter(Boolean).join(" · ")}
                </span>
              </div>
              {item.quote && (
                <p className="memory-candidate-quote">
                  {t("来源原话")}：{item.quote}
                </p>
              )}
              <div className="memory-actions">
                <Button disabled={Boolean(busy)} onClick={() => void decide(item, "promote")}>
                  <Check size={16} aria-hidden="true" />
                  {t("晋升")}
                </Button>
                <Button danger disabled={Boolean(busy)} onClick={() => void decide(item, "reject")}>
                  <X size={16} aria-hidden="true" />
                  {t("丢弃")}
                </Button>
              </div>
            </article>
          ))}
        </>
      )}

      {recalls.length > 0 && (
        <>
          <h4>{t("召回冲突")}</h4>
          <p className="muted">{t("这条已是记忆，但与人工资料冲突；暂停后不会再注入上下文。")}</p>
          {recalls.map((item) => (
            <article key={item.id} className="memory-candidate">
              <div className="memory-candidate-head">
                <strong>{item.content}</strong>
              </div>
              <div className="memory-actions">
                <Button disabled={Boolean(busy)} onClick={() => void decide(item, "keep")}>
                  <Check size={16} aria-hidden="true" />
                  {t("保留召回")}
                </Button>
                <Button danger disabled={Boolean(busy)} onClick={() => void decide(item, "suppress")}>
                  <ShieldOff size={16} aria-hidden="true" />
                  {t("暂停召回")}
                </Button>
              </div>
            </article>
          ))}
        </>
      )}
    </Card>
  );
}
