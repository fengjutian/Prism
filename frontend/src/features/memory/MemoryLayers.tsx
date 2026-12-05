import {useCallback, useEffect, useState} from "react";
import {Card, Select} from "../../shared/ui/kit";
import {api} from "../../api";
import type {Agent, MemoryEpisode, MemoryJournalEntry} from "../../types";
import {time} from "../../shared/format";
import {usePreferences} from "../../preferences/Preferences";

/** 情景（L2.5）与日志（L4）：只读，用来解释「这条记忆怎么来的」。 */
export function MemoryLayers({agents}: {agents: Agent[]}) {
  const {t, language} = usePreferences();
  const [agentId, setAgentId] = useState("");
  const [episodes, setEpisodes] = useState<MemoryEpisode[]>([]);
  const [journal, setJournal] = useState<MemoryJournalEntry[]>([]);
  const [error, setError] = useState("");

  const reload = useCallback(async (id: string) => {
    try {
      const [nextEpisodes, nextJournal] = await Promise.all([api.memoryEpisodes(id), api.memoryJournal(id)]);
      setEpisodes(nextEpisodes.items);
      setJournal(nextJournal.items);
      setError("");
    } catch (err) {
      setError(String(err));
    }
  }, []);

  useEffect(() => {
    if (!agentId) {
      setEpisodes([]);
      setJournal([]);
      return;
    }
    void reload(agentId);
  }, [agentId, reload]);

  return (
    <Card size="small" title={t("情景与日志")}>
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
      {agentId && (
        <>
          <h4>{t("情景")}</h4>
          {!episodes.length && <p className="muted">{t("还没有情景记录（提炼开启后才会生成）。")}</p>}
          {episodes.map((item) => (
            <article key={item.id} className="memory-candidate">
              <p>{item.summary}</p>
              <small className="muted">
                {item.emotion} · {item.intensity} · {time(item.occurred_at, language)}
              </small>
            </article>
          ))}
          <h4>{t("日志")}</h4>
          {!journal.length && <p className="muted">{t("还没有日志记录。")}</p>}
          {journal.map((item) => (
            <article key={item.id} className="memory-candidate">
              <p>
                {item.action} · {item.actor}
              </p>
              <small className="muted">
                {item.note || item.atom_id || item.candidate_id} · {time(item.timestamp, language)}
              </small>
            </article>
          ))}
        </>
      )}
    </Card>
  );
}
