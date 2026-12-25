import {useCallback, useEffect, useState} from "react";
import {Spin} from "@prism/ui";
import {api} from "../../api";
import type {MemoryEpisode, MemoryJournalEntry} from "../../types";
import {time} from "../../shared/format";
import {usePreferences} from "../../preferences/Preferences";

/** 情景（L2.5）与日志（L4）：只读，用来解释「这条记忆怎么来的」。Agent 由页面级范围决定。 */
export function MemoryLayers({agentId}: {agentId: string}) {
  const {t, language} = usePreferences();
  const [episodes, setEpisodes] = useState<MemoryEpisode[]>([]);
  const [journal, setJournal] = useState<MemoryJournalEntry[]>([]);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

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
      setLoading(false);
      return;
    }
    let active = true;
    setLoading(true);
    void reload(agentId).finally(() => {
      if (active) setLoading(false);
    });
    return () => {
      active = false;
    };
  }, [agentId, reload]);

  if (!agentId) {
    return <p className="muted">{t("先在上方选一个 Agent，再看它的情景与日志。")}</p>;
  }

  if (loading) {
    return (
      <p role="status" className="muted">
        <Spin size="small" /> {t("加载中…")}
      </p>
    );
  }

  return (
    <div className="memory-layers">
      {error && <p role="alert">{error}</p>}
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
    </div>
  );
}
