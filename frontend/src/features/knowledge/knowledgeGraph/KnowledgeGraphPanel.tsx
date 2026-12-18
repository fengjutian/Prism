import {Button, Input, Progress} from "@prism/ui";
import {useCallback, useEffect, useState} from "react";
import {api} from "../../../api";
import {usePreferences} from "../../../preferences/Preferences";
import type {
  KnowledgeGraphEntityDetail,
  KnowledgeGraphSearchResponse,
  KnowledgeGraphStatus,
} from "../../../types";

export function KnowledgeGraphPanel({baseId, onError}: {baseId: string; onError: (err: unknown) => void}) {
  const {t} = usePreferences();
  const [status, setStatus] = useState<KnowledgeGraphStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [building, setBuilding] = useState(false);
  const [query, setQuery] = useState("");
  const [searching, setSearching] = useState(false);
  const [result, setResult] = useState<KnowledgeGraphSearchResponse | null>(null);
  const [entityDetail, setEntityDetail] = useState<KnowledgeGraphEntityDetail | null>(null);
  const [entityLoading, setEntityLoading] = useState(false);

  const loadStatus = useCallback(async () => {
    try {
      setStatus(await api.knowledgeGraphStatus(baseId));
    } catch (err) {
      onError(err);
    } finally {
      setLoading(false);
    }
  }, [baseId, onError]);

  useEffect(() => {
    setResult(null);
    setEntityDetail(null);
    setStatus(null);
    setLoading(true);
    void loadStatus();
  }, [loadStatus]);

  const job = status?.job ?? null;
  const working = job?.status === "pending" || job?.status === "running";

  useEffect(() => {
    if (!working) return;
    const timer = window.setTimeout(() => void loadStatus(), 2000);
    return () => window.clearTimeout(timer);
  }, [working, loadStatus]);

  async function build() {
    if (building || working) return;
    setBuilding(true);
    try {
      await api.buildKnowledgeGraph(baseId);
      await loadStatus();
    } catch (err) {
      onError(err);
    } finally {
      setBuilding(false);
    }
  }

  async function search() {
    const text = query.trim();
    if (!text || searching) return;
    setSearching(true);
    setEntityDetail(null);
    try {
      setResult(await api.searchKnowledgeGraph(baseId, text));
    } catch (err) {
      onError(err);
    } finally {
      setSearching(false);
    }
  }

  async function loadEntity(name: string) {
    if (entityLoading) return;
    setEntityLoading(true);
    try {
      setEntityDetail(await api.knowledgeGraphEntity(baseId, name));
    } catch (err) {
      onError(err);
    } finally {
      setEntityLoading(false);
    }
  }

  const percent = job
    ? job.total_chunks > 0
      ? Math.round((job.processed_chunks / job.total_chunks) * 100)
      : job.total_documents > 0
        ? Math.round((job.processed_documents / job.total_documents) * 100)
        : 0
    : 0;

  return (
    <section className="knowledge-graph-panel" aria-label={t("知识图谱")}>
      <div className="knowledge-drawer-toolbar">
        <h2>{t("知识图谱")}</h2>
        <Button
          type="primary"
          size="small"
          loading={building}
          disabled={building || working || loading}
          onClick={() => void build()}
        >
          {working ? t("构建中") : status?.stats.built ? t("重新构建") : t("构建图谱")}
        </Button>
      </div>
      {status && (
        <small className="muted">
          {t(
            "实体 {0} · 关系 {1} · 文档 {2}/{3}",
            status.stats.entities,
            status.stats.relations,
            status.stats.documents_ready,
            status.stats.documents_total,
          )}
        </small>
      )}
      {working && job && <Progress percent={percent} size="small" />}
      {job?.status === "failed" && (
        <small role="alert" className="knowledge-graph-error">
          {job.error || t("图谱构建失败")}
        </small>
      )}
      {job?.status === "succeeded" && job.error && <small className="muted">{job.error}</small>}
      {!loading && status && !status.stats.built && !working && (
        <small className="muted">{t("还没有构建图谱。构建会调用模型抽取实体与关系。")}</small>
      )}
      <form
        className="knowledge-graph-search"
        onSubmit={(event) => {
          event.preventDefault();
          void search();
        }}
      >
        <label>
          {t("检索图谱")}
          <Input
            value={query}
            maxLength={2000}
            disabled={searching}
            placeholder={t("输入实体名或问题")}
            onChange={(event) => setQuery(event.target.value)}
          />
        </label>
        <Button type="submit" size="small" loading={searching} disabled={searching || !query.trim()}>
          {t("检索")}
        </Button>
      </form>
      {result && (
        <div className="knowledge-graph-result" role="status">
          {!!result.entities.length && (
            <div className="knowledge-graph-entities">
              {result.entities.map((entity) => (
                <Button
                  key={entity.id}
                  size="small"
                  type={entityDetail?.entity.id === entity.id ? "primary" : "default"}
                  disabled={entityLoading}
                  onClick={() => void loadEntity(entity.name)}
                >
                  {entity.name}
                </Button>
              ))}
            </div>
          )}
          {entityDetail && (
            <div className="knowledge-graph-entity">
              <strong>{entityDetail.entity.name}</strong>
              <small className="muted">
                {entityDetail.entity.type} · {t("提及 {0} 次", entityDetail.entity.mentions)}
              </small>
              {entityDetail.entity.description && <p>{entityDetail.entity.description}</p>}
              {!!entityDetail.relations.length && (
                <ul>
                  {entityDetail.relations.map((relation) => (
                    <li key={`${relation.source}-${relation.target}-${relation.label}`}>
                      {relation.source} → {relation.label} → {relation.target}
                    </li>
                  ))}
                </ul>
              )}
              {!!entityDetail.chunks.length && (
                <ul>
                  {entityDetail.chunks.map((chunk) => (
                    <li key={chunk.chunk_id}>
                      <strong>{chunk.document}</strong>
                      <span>{chunk.text}</span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}
          {!!result.facts.length && (
            <ul>
              {result.facts.map((fact) => (
                <li key={fact}>{fact}</li>
              ))}
            </ul>
          )}
          {!!result.chunks.length && (
            <ul>
              {result.chunks.map((chunk) => (
                <li key={chunk.chunk_id}>
                  <strong>{chunk.document}</strong>
                  <span>{chunk.text}</span>
                </li>
              ))}
            </ul>
          )}
          {!result.facts.length && !result.chunks.length && (
            <small className="muted">{t("没有命中图谱实体。")}</small>
          )}
        </div>
      )}
    </section>
  );
}
