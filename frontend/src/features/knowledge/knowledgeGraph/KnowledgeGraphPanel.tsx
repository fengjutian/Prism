import {Alert, Button, Card, Empty, Form, Input, Progress, Statistic, Tabs, Tag} from "@prism/ui";
import {useCallback, useEffect, useState} from "react";
import {api} from "../../../api";
import {usePreferences} from "../../../preferences/Preferences";
import type {
  KnowledgeGraphAlias,
  KnowledgeGraphAliasPreview,
  KnowledgeGraphAliasSuggestion,
  KnowledgeGraphCommunity,
  KnowledgeGraphEntityDetail,
  KnowledgeGraphSearchResponse,
  KnowledgeGraphStatus,
} from "../../../types";
import {KnowledgeGraphCanvas} from "./KnowledgeGraphCanvas";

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
  const [communities, setCommunities] = useState<KnowledgeGraphCommunity[]>([]);
  const [buildingCommunities, setBuildingCommunities] = useState(false);
  const [aliases, setAliases] = useState<KnowledgeGraphAlias[]>([]);
  const [aliasName, setAliasName] = useState("");
  const [canonicalName, setCanonicalName] = useState("");
  const [savingAlias, setSavingAlias] = useState(false);
  const [aliasSuggestions, setAliasSuggestions] = useState<KnowledgeGraphAliasSuggestion[]>([]);
  const [aliasPreview, setAliasPreview] = useState<KnowledgeGraphAliasPreview | null>(null);
  const [checkingAlias, setCheckingAlias] = useState(false);
  const [focusKey, setFocusKey] = useState("");

  const loadStatus = useCallback(async () => {
    try {
      setStatus(await api.knowledgeGraphStatus(baseId));
    } catch (err) {
      onError(err);
    } finally {
      setLoading(false);
    }
  }, [baseId, onError]);

  const loadCommunities = useCallback(async () => {
    try {
      setCommunities(await api.knowledgeGraphCommunities(baseId));
    } catch (err) {
      onError(err);
    }
  }, [baseId, onError]);

  const loadAliases = useCallback(async () => {
    try {
      setAliases(await api.knowledgeGraphAliases(baseId));
    } catch (err) {
      onError(err);
    }
  }, [baseId, onError]);

  useEffect(() => {
    setResult(null);
    setEntityDetail(null);
    setStatus(null);
    setCommunities([]);
    setAliases([]);
    setAliasSuggestions([]);
    setAliasPreview(null);
    setFocusKey("");
    setLoading(true);
    void loadStatus();
    void loadCommunities();
    void loadAliases();
  }, [loadStatus, loadCommunities, loadAliases]);

  const job = status?.job ?? null;
  const working = job?.status === "pending" || job?.status === "running";
  const communityJob = status?.community_job ?? null;
  const communityWorking = communityJob?.status === "pending" || communityJob?.status === "running";

  useEffect(() => {
    if (!working && !communityWorking) return;
    const timer = window.setTimeout(() => void loadStatus(), 2000);
    return () => window.clearTimeout(timer);
  }, [working, communityWorking, loadStatus]);

  useEffect(() => {
    if (!communityWorking && communityJob?.status === "succeeded") {
      void loadCommunities();
    }
  }, [communityWorking, communityJob?.status, loadCommunities]);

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

  async function buildCommunities() {
    if (buildingCommunities || communityWorking) return;
    setBuildingCommunities(true);
    try {
      await api.buildKnowledgeGraphCommunities(baseId);
      await loadStatus();
    } catch (err) {
      onError(err);
    } finally {
      setBuildingCommunities(false);
    }
  }

  async function saveAlias() {
    const alias = aliasName.trim();
    const canonical = canonicalName.trim();
    if (!alias || !canonical || savingAlias) return;
    setSavingAlias(true);
    try {
      await api.upsertKnowledgeGraphAlias(baseId, alias, canonical);
      setAliasName("");
      setCanonicalName("");
      setAliasSuggestions([]);
      setAliasPreview(null);
      await loadAliases();
      await loadStatus();
    } catch (err) {
      onError(err);
    } finally {
      setSavingAlias(false);
    }
  }

  async function findAliasSuggestions() {
    const alias = aliasName.trim();
    if (!alias || checkingAlias) return;
    setCheckingAlias(true);
    try {
      setAliasSuggestions(await api.suggestKnowledgeGraphAliases(baseId, alias));
    } catch (err) {
      onError(err);
    } finally {
      setCheckingAlias(false);
    }
  }

  async function previewAlias() {
    const alias = aliasName.trim();
    const canonical = canonicalName.trim();
    if (!alias || !canonical || checkingAlias) return;
    setCheckingAlias(true);
    try {
      setAliasPreview(await api.previewKnowledgeGraphAlias(baseId, alias, canonical));
    } catch (err) {
      onError(err);
    } finally {
      setCheckingAlias(false);
    }
  }

  async function removeAlias(aliasKey: string) {
    if (savingAlias) return;
    setSavingAlias(true);
    try {
      await api.deleteKnowledgeGraphAlias(baseId, aliasKey);
      await loadAliases();
      await loadStatus();
    } catch (err) {
      onError(err);
    } finally {
      setSavingAlias(false);
    }
  }

  async function search() {
    const text = query.trim();
    if (!text || searching) return;
    setSearching(true);
    setEntityDetail(null);
    try {
      const next = await api.searchKnowledgeGraph(baseId, text);
      setResult(next);
      setFocusKey(next.entities[0]?.id ?? "");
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

  function openEntity(name: string, key: string) {
    setFocusKey(key);
    void loadEntity(name);
  }

  const communityCount = communities.filter((item) => item.kind === "community").length;
  const statusColor = working ? "processing" : status?.stats.built ? "success" : "default";
  const percent = job
    ? job.total_chunks > 0
      ? Math.round((job.processed_chunks / job.total_chunks) * 100)
      : job.total_documents > 0
        ? Math.round((job.processed_documents / job.total_documents) * 100)
        : 0
    : 0;
  const communityPercent = communityJob
    ? communityJob.total_documents > 0
      ? Math.round((communityJob.processed_documents / communityJob.total_documents) * 100)
      : 0
    : 0;

  return (
    <section className="knowledge-graph-panel" aria-label={t("知识图谱")}>
      <Card
        size="small"
        className="knowledge-graph-overview"
        title={
          <span className="knowledge-graph-title-row">
            <strong>{t("知识图谱")}</strong>
            <Tag color={statusColor}>
              {status
                ? working
                  ? t("构建中")
                  : status.stats.built
                    ? t("已构建")
                    : t("未构建")
                : t("加载中")}
            </Tag>
          </span>
        }
        extra={
          <Button
            type="primary"
            size="small"
            loading={building}
            disabled={building || working || loading}
            onClick={() => void build()}
          >
            {working ? t("构建中") : status?.stats.built ? t("重新构建") : t("构建图谱")}
          </Button>
        }
      >
        <p className="knowledge-graph-lead muted">{t("按知识库构建图谱；构建会调用模型抽取实体与关系。")}</p>
        <div className="knowledge-graph-stats">
          <Statistic
            title={t("可检索文档")}
            value={status ? `${status.stats.documents_ready}/${status.stats.documents_total}` : "—"}
          />
          <Statistic title={t("实体")} value={status?.stats.entities ?? "—"} />
          <Statistic title={t("关系")} value={status?.stats.relations ?? "—"} />
          <Statistic title={t("社区")} value={status ? communityCount : "—"} />
        </div>
        {working && job && <Progress percent={percent} size="small" />}
        {job?.status === "failed" && (
          <Alert type="error" showIcon message={t("图谱构建失败")} description={job.error || undefined} />
        )}
        {job?.status === "succeeded" && job.error && (
          <Alert type="warning" showIcon message={t("图谱构建部分完成")} description={job.error} />
        )}
      </Card>

      <Tabs
        lazy
        defaultActiveKey="graph"
        items={[
          {
            key: "graph",
            label: t("图谱浏览"),
            children: (
              <div className="knowledge-graph-tab-body">
                {status?.stats.built ? (
                  <>
                    <Card size="small" title={t("图谱画布")}>
                      <KnowledgeGraphCanvas
                        baseId={baseId}
                        refreshKey={`${status.job?.id ?? ""}:${status.job?.finished_at ?? ""}`}
                        focusKey={focusKey}
                        onError={onError}
                        onEntitySelect={(name, key) => openEntity(name, key)}
                      />
                    </Card>
                    <Card size="small" title={t("图谱检索")}>
                      <Form className="knowledge-graph-search" onSubmit={() => void search()}>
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
                        <Button
                          type="submit"
                          size="small"
                          loading={searching}
                          disabled={searching || !query.trim()}
                        >
                          {t("检索")}
                        </Button>
                      </Form>
                      {result ? (
                        <div className="knowledge-graph-result" role="status">
                          {!!result.entities.length && (
                            <div className="knowledge-graph-entities">
                              {result.entities.map((entity) => (
                                <Button
                                  key={entity.id}
                                  size="small"
                                  type={entityDetail?.entity.id === entity.id ? "primary" : "default"}
                                  disabled={entityLoading}
                                  onClick={() => openEntity(entity.name, entity.id)}
                                >
                                  {entity.name}
                                </Button>
                              ))}
                            </div>
                          )}
                          {!!result.facts.length && (
                            <ul>
                              {result.facts.map((fact) => (
                                <li key={fact}>{fact}</li>
                              ))}
                            </ul>
                          )}
                          {!!result.communities?.length && (
                            <div className="knowledge-graph-result-communities">
                              {result.communities.map((community) => (
                                <article key={community.id} className="knowledge-graph-community">
                                  <strong>{community.title}</strong>
                                  <small className="muted">
                                    {community.kind} · L{community.level ?? 1} ·{" "}
                                    {community.sensitivity || "L1"}
                                  </small>
                                  <p>{community.summary}</p>
                                </article>
                              ))}
                            </div>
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
                          {!result.facts.length && !result.chunks.length && !result.communities?.length && (
                            <small className="muted">{t("没有命中图谱实体。")}</small>
                          )}
                        </div>
                      ) : (
                        <small className="muted">
                          {t("输入实体名或问题，检索关系事实、社区摘要和证据片段。")}
                        </small>
                      )}
                    </Card>
                  </>
                ) : (
                  <Card size="small">
                    <Empty
                      image={Empty.PRESENTED_IMAGE_SIMPLE}
                      description={
                        working
                          ? t("图谱构建中，请稍候。")
                          : t("还没有构建图谱。构建会调用模型抽取实体与关系。")
                      }
                    />
                  </Card>
                )}
                {entityDetail && (
                  <Card size="small" title={t("实体详情")}>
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
                  </Card>
                )}
              </div>
            ),
          },
          {
            key: "communities",
            label: t("社区摘要"),
            children: (
              <div className="knowledge-graph-tab-body">
                <Card
                  size="small"
                  title={t("社区摘要")}
                  extra={
                    <Button
                      size="small"
                      loading={buildingCommunities}
                      disabled={buildingCommunities || communityWorking || !status?.stats.built}
                      onClick={() => void buildCommunities()}
                    >
                      {communityWorking ? t("生成中") : t("生成社区摘要")}
                    </Button>
                  }
                >
                  <p className="knowledge-graph-lead muted">
                    {t("社区摘要会参与知识库检索，并生成可回链的 [C] 引用。")}
                  </p>
                  {communityWorking && communityJob && <Progress percent={communityPercent} size="small" />}
                  {communityJob?.status === "failed" && (
                    <Alert
                      type="error"
                      showIcon
                      message={t("社区摘要生成失败")}
                      description={communityJob.error || undefined}
                    />
                  )}
                  {communities.length ? (
                    <div className="knowledge-graph-communities">
                      {communities.map((community) => (
                        <article key={community.id} className="knowledge-graph-community">
                          <strong>{community.title}</strong>
                          <small className="muted">
                            {t("实体 {0} · 关系 {1}", community.entity_count, community.relation_count)}
                            {community.level ? ` · L${community.level}` : ""}
                            {community.sensitivity ? ` · ${community.sensitivity}` : ""}
                          </small>
                          <p>{community.summary}</p>
                        </article>
                      ))}
                    </div>
                  ) : (
                    <Empty
                      image={Empty.PRESENTED_IMAGE_SIMPLE}
                      description={
                        status?.stats.built
                          ? t("还没有社区摘要，点击右上角生成。")
                          : t("先构建知识图谱，再生成社区摘要。")
                      }
                    />
                  )}
                </Card>
              </div>
            ),
          },
          {
            key: "aliases",
            label: t("实体别名"),
            children: (
              <div className="knowledge-graph-tab-body">
                <Card size="small" title={t("实体别名")} extra={<Tag>{t("{0} 条规则", aliases.length)}</Tag>}>
                  <p className="knowledge-graph-lead muted">
                    {t("别名会在下次图谱重建时合并；可以先查找相似实体并预览影响。")}
                  </p>
                  <Form className="knowledge-graph-alias-form" onSubmit={() => void saveAlias()}>
                    <Input
                      value={aliasName}
                      maxLength={255}
                      disabled={savingAlias}
                      placeholder={t("别名，例如：预算")}
                      onChange={(event) => setAliasName(event.target.value)}
                    />
                    <Input
                      value={canonicalName}
                      maxLength={255}
                      disabled={savingAlias}
                      placeholder={t("规范名，例如：预算管理")}
                      onChange={(event) => setCanonicalName(event.target.value)}
                    />
                    <Button
                      type="submit"
                      size="small"
                      loading={savingAlias}
                      disabled={savingAlias || !aliasName.trim() || !canonicalName.trim()}
                    >
                      {t("添加别名")}
                    </Button>
                  </Form>
                  <div className="knowledge-graph-alias-actions">
                    <Button
                      type="button"
                      size="small"
                      loading={checkingAlias}
                      disabled={checkingAlias || !aliasName.trim()}
                      onClick={() => void findAliasSuggestions()}
                    >
                      {t("查找相似")}
                    </Button>
                    <Button
                      type="button"
                      size="small"
                      loading={checkingAlias}
                      disabled={checkingAlias || !aliasName.trim() || !canonicalName.trim()}
                      onClick={() => void previewAlias()}
                    >
                      {t("合并预览")}
                    </Button>
                  </div>
                  {!!aliasSuggestions.length && (
                    <div className="knowledge-graph-alias-suggestions">
                      <small className="muted">{t("相似实体（分数越高越可能同名）")}</small>
                      <div className="knowledge-graph-entities">
                        {aliasSuggestions.map((suggestion) => (
                          <Button
                            key={suggestion.name_key}
                            size="small"
                            disabled={checkingAlias}
                            onClick={() => {
                              setCanonicalName(suggestion.name);
                              setAliasPreview(null);
                            }}
                          >
                            {suggestion.name} ({suggestion.score})
                          </Button>
                        ))}
                      </div>
                    </div>
                  )}
                  {aliasPreview && (
                    <Alert
                      type={aliasPreview.would_create_cycle ? "error" : "info"}
                      showIcon
                      message={t("合并预览")}
                      description={
                        <>
                          {t(
                            "合并预览：{0} 次提及、{1} 条关系会归并；{2} 条关系将变成自环；影响 {3} 篇文档。",
                            aliasPreview.alias_mentions,
                            aliasPreview.alias_relations,
                            aliasPreview.self_loops,
                            aliasPreview.document_count,
                          )}
                          {aliasPreview.would_create_cycle ? ` ${t("会形成循环，无法保存。")}` : ""}
                        </>
                      }
                    />
                  )}
                  {aliases.length ? (
                    <ul className="knowledge-graph-alias-list">
                      {aliases.map((alias) => (
                        <li key={alias.id}>
                          <span>
                            {alias.alias_name} → {alias.canonical_name}
                          </span>
                          <Button
                            type="text"
                            size="small"
                            disabled={savingAlias}
                            onClick={() => void removeAlias(alias.alias_key)}
                          >
                            {t("删除")}
                          </Button>
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <Empty
                      image={Empty.PRESENTED_IMAGE_SIMPLE}
                      description={t("还没有别名规则。别名会在下次图谱重建时合并。")}
                    />
                  )}
                </Card>
              </div>
            ),
          },
        ]}
      />
    </section>
  );
}
