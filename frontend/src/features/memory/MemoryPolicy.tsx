import {useEffect, useState} from "react";
import {request} from "../../api";
import {usePreferences} from "../../preferences/Preferences";
import {Button, Card, Field, Input, Select} from "../../shared/ui/kit";
import type {Agent, Memory} from "../../types";

type Policy = {profile: string; instructions: string; suppressed_ids: string[]; reviewed_ids: string[]};
type Review = {policy: Policy; pending: Memory[]; decided: Memory[]};

export function MemoryPolicy({agents}: {agents: Agent[]}) {
  const {t} = usePreferences();
  const [agentId, setAgentId] = useState("");
  return (
    <Card size="small" title={t("强记忆与审阅")}>
      <Select
        label={t("选择 Agent")}
        placeholder={t("请选择")}
        value={agentId}
        disabled={!agents.length}
        options={agents.map((agent) => ({value: agent.id, label: agent.name}))}
        onChange={(value) => setAgentId(String(value))}
      />
      {agentId && <Editor key={agentId} agentId={agentId} />}
    </Card>
  );
}

function Editor({agentId}: {agentId: string}) {
  const {t} = usePreferences();
  const [review, setReview] = useState<Review>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [recordStatus, setRecordStatus] = useState("not_checked");
  const path = `/agents/${agentId}/memory-policy`;
  const statusLabel = (value: string): string => {
    const labels: Record<string, string> = {
      complete: t("核对完成"),
      partial: t("部分待查"),
      uncertain: t("无法确定，原记忆未改"),
      unavailable: t("语义检查不可用"),
      failed: t("核对失败"),
      stale: t("资料已变，请重新核对"),
      disabled: t("普通记忆未启用"),
      too_large: t("文档过长"),
      not_checked: t("尚未核对"),
    };
    return labels[value] ?? value;
  };
  useEffect(() => {
    let active = true;
    request<Review>(path)
      .then((value) => {
        if (active) setReview(value);
      })
      .catch((error) => {
        if (active) setError(String(error));
      });
    request<{status: string}>(`${path}/review-status`)
      .then((value) => {
        if (active) setRecordStatus(value.status || "not_checked");
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, [path]);
  async function reconcile() {
    setBusy(true);
    setError("");
    try {
      await request(`${path}/reconcile`, {method: "POST"});
      setReview(await request<Review>(path));
      const status = await request<{status: string}>(`${path}/review-status`);
      setRecordStatus(status.status || "not_checked");
    } catch (error) {
      setError(String(error));
    } finally {
      setBusy(false);
    }
  }
  async function save(policy: Policy) {
    setBusy(true);
    setError("");
    try {
      await request(path, {method: "PUT", body: JSON.stringify(policy)});
      setReview(await request<Review>(path));
    } catch (error) {
      setError(String(error));
    } finally {
      setBusy(false);
    }
  }
  function decide(id: string, pause: boolean) {
    if (!review) return;
    const policy = review.policy;
    void save({
      ...policy,
      suppressed_ids: [...policy.suppressed_ids.filter((value) => value !== id), ...(pause ? [id] : [])],
      reviewed_ids: [...policy.reviewed_ids.filter((value) => value !== id), ...(pause ? [] : [id])],
    });
  }
  return (
    <>
      {error && <p role="alert">{error}</p>}
      {review && (
        <>
          <Field label={t("用户资料")}>
            <Input.TextArea
              value={review.policy.profile}
              maxLength={4000}
              disabled={busy}
              onChange={(event) =>
                setReview({...review, policy: {...review.policy, profile: event.target.value}})
              }
            />
          </Field>
          <Field label={t("手工记忆")}>
            <Input.TextArea
              value={review.policy.instructions}
              maxLength={4000}
              disabled={busy}
              onChange={(event) =>
                setReview({...review, policy: {...review.policy, instructions: event.target.value}})
              }
            />
          </Field>
          <Button disabled={busy} onClick={() => void save(review.policy)}>
            {t("保存资料")}
          </Button>
          <p className="muted">
            {t("对账状态")}：{statusLabel(recordStatus)}
          </p>
          <Button disabled={busy} onClick={() => void reconcile()}>
            {t("语义对账")}
          </Button>
          {review.decided.length > 0 && <h4>{t("已审记忆")}</h4>}
          {review.decided.map((memory) => {
            const paused = review.policy.suppressed_ids.includes(memory.id);
            return (
              <div key={memory.id}>
                <p>
                  {memory.content} · {paused ? t("已暂停") : t("允许召回")}
                </p>
                <Button disabled={busy} onClick={() => decide(memory.id, !paused)}>
                  {paused ? t("恢复召回") : t("暂停召回")}
                </Button>
              </div>
            );
          })}
        </>
      )}
    </>
  );
}
