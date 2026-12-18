import {UnstyledButton} from "@prism/ui";
import {useCallback, useEffect, useState} from "react";
import {Check, ShieldOff, X} from "lucide-react";
import {Button} from "@prism/ui";
import {api} from "../../api";
import type {Agent, MemoryReviewItem} from "../../types";
import {usePreferences} from "../../preferences/Preferences";

/**
 * 待审：事实候选（晋升/丢弃）与召回冲突（保留/暂停）在同一个队列里。
 * 队列按 Agent 隔离，所以没选 Agent 时先让人挑一个，而不是摆一个空下拉框。
 */
export function MemoryReview({
  agents,
  agentId,
  onError,
  onPickAgent,
  onChanged,
}: {
  agents: Agent[];
  agentId: string;
  onError: (err: unknown) => void;
  onPickAgent: (agentId: string) => void;
  onChanged: () => void;
}) {
  const {t} = usePreferences();
  const [items, setItems] = useState<MemoryReviewItem[]>([]);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  const reload = useCallback(async (id: string) => {
    setLoading(true);
    try {
      const body = await api.memoryReview(id);
      setItems(body.items);
      setError("");
    } catch (err) {
      setError(String(err));
    } finally {
      setLoading(false);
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

  if (!agentId) {
    return (
      <div className="memory-review">
        <div className="memory-review-head">
          <h3>{t("待审")}</h3>
        </div>
        <p className="muted">{t("待审按 Agent 隔离。选一个 Agent，查看它的事实候选与召回冲突。")}</p>
        {!agents.length && <p className="muted">{t("还没有 Agent。")}</p>}
        <div className="memory-agent-chips">
          {agents.map((agent) => (
            <UnstyledButton
              key={agent.id}
              type="button"
              className="memory-agent-chip"
              onClick={() => onPickAgent(agent.id)}
            >
              {agent.name}
            </UnstyledButton>
          ))}
        </div>
      </div>
    );
  }

  const candidates = items.filter((item) => item.kind === "candidate");
  const recalls = items.filter((item) => item.kind === "recall");
  const pending = candidates.length + recalls.length;

  return (
    <div className="memory-review">
      <div className="memory-review-head">
        <h3>{t("待审")}</h3>
        <span className="memory-count">{t("共 {0} 条", pending)}</span>
      </div>
      <p className="muted">{t("晋升后成为正式记忆；暂停后的召回不会再进入上下文。")}</p>
      {error && <p role="alert">{error}</p>}
      {loading && !pending && <p className="muted">{t("加载中…")}</p>}
      {!loading && !pending && <p className="muted">{t("这个 Agent 没有待审项。")}</p>}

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
                <Button
                  icon={<Check size={16} aria-hidden="true" />}
                  disabled={Boolean(busy)}
                  onClick={() => void decide(item, "promote")}
                >
                  {t("晋升")}
                </Button>
                <Button
                  danger
                  icon={<X size={16} aria-hidden="true" />}
                  disabled={Boolean(busy)}
                  onClick={() => void decide(item, "reject")}
                >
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
                <Button
                  icon={<Check size={16} aria-hidden="true" />}
                  disabled={Boolean(busy)}
                  onClick={() => void decide(item, "keep")}
                >
                  {t("保留召回")}
                </Button>
                <Button
                  danger
                  icon={<ShieldOff size={16} aria-hidden="true" />}
                  disabled={Boolean(busy)}
                  onClick={() => void decide(item, "suppress")}
                >
                  {t("暂停召回")}
                </Button>
              </div>
            </article>
          ))}
        </>
      )}
    </div>
  );
}
