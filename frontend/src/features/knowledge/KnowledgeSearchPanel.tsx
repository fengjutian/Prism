import {Button, Empty, Input, List, Space, Typography} from "@ui/kit";
import {type RefObject, useLayoutEffect, useRef, useState} from "react";
import {api} from "../../api";
import {usePreferences} from "../../preferences/Preferences";
import type {KnowledgePassage, KnowledgeSearchDiagnostics, KnowledgeSearchHit} from "../../types";
import {KnowledgeOriginal} from "./KnowledgeOriginal";

export function KnowledgeSearchPanel({baseId, sectionRef, onError}: {
  baseId: string;
  sectionRef: RefObject<HTMLElement | null>;
  onError: (error: unknown) => void;
}) {
  const {t} = usePreferences();
  const [hits, setHits] = useState<KnowledgeSearchHit[]>([]);
  const [diagnostics, setDiagnostics] = useState<KnowledgeSearchDiagnostics>();
  const [query, setQuery] = useState("");
  const [categoryFilter, setCategoryFilter] = useState("");
  const [sourceFilter, setSourceFilter] = useState("");
  const [searched, setSearched] = useState(false);
  const [passage, setPassage] = useState<{hit: KnowledgeSearchHit; items: KnowledgePassage[]} | null>(null);
  const [searching, setSearching] = useState(false);
  const [previewing, setPreviewing] = useState(false);
  const searchRequest = useRef(0);
  const previewRequest = useRef(0);

  useLayoutEffect(() => () => {
    searchRequest.current++;
    previewRequest.current++;
  }, []);

  async function runSearch() {
    if (!query.trim()) return;
    const request = ++searchRequest.current;
    previewRequest.current++;
    setPreviewing(false);
    setPassage(null);
    setSearching(true);
    try {
      const result = await api.searchKnowledge(baseId, query.trim(), 4, true, {
        category: categoryFilter.trim(),
        source: sourceFilter.trim(),
      });
      if (request !== searchRequest.current) return;
      setHits(result.hits);
      setDiagnostics(result.diagnostics);
      setSearched(true);
    } catch (error) {
      if (request === searchRequest.current) onError(error);
    } finally {
      if (request === searchRequest.current) setSearching(false);
    }
  }

  async function openPassage(hit: KnowledgeSearchHit) {
    const request = ++previewRequest.current;
    setPreviewing(true);
    try {
      const items = await api.knowledgePassages(baseId, hit.document_id, hit.seq);
      if (request === previewRequest.current) setPassage({hit, items});
    } catch (error) {
      if (request === previewRequest.current) onError(error);
    } finally {
      if (request === previewRequest.current) setPreviewing(false);
    }
  }

  function closePassage() {
    previewRequest.current++;
    setPreviewing(false);
    setPassage(null);
  }

  return (
            <section className="knowledge-drawer-section" ref={sectionRef}>
              <h2>{t("检索测试")}</h2>
              <details>
                <summary>{t("按文档元数据筛选")}</summary>
                <Space wrap>
                  <Input
                    aria-label={t("分类")}
                    placeholder={t("分类")}
                    value={categoryFilter}
                    maxLength={120}
                    onChange={(event) => setCategoryFilter(event.target.value)}
                  />
                  <Input
                    aria-label={t("来源")}
                    placeholder={t("来源")}
                    value={sourceFilter}
                    maxLength={500}
                    onChange={(event) => setSourceFilter(event.target.value)}
                  />
                </Space>
              </details>
              <Input.Search
                value={query}
                allowClear
                placeholder={t("例如 预算超支怎么办")}
                enterButton={t("测试")}
                loading={searching}
                onChange={(event) => setQuery(event.target.value)}
                onSearch={() => void runSearch()}
              />

              {diagnostics && (
                <details>
                  <summary>{t("检索诊断")}</summary>
                  <p>
                    {t(
                      "扫描 {0} 个片段，召回 {1} 个候选",
                      diagnostics.scanned_chunks,
                      diagnostics.candidates,
                    )}
                  </p>
                  {!!diagnostics.indexed_candidates && (
                    <p>{t("关键词索引额外召回 {0} 个片段", diagnostics.indexed_candidates)}</p>
                  )}
                  {!!diagnostics.vector_indexed_candidates && (
                    <p>{t("向量索引额外召回 {0} 个片段", diagnostics.vector_indexed_candidates)}</p>
                  )}
                  {diagnostics.scan_truncated && (
                    <p role="status">{t("基础扫描已到上限，仍可能遗漏未召回的片段。")}</p>
                  )}
                  {diagnostics.mode === "hybrid" && (
                    <p>
                      {t(
                        "关键词候选 {0}，向量候选 {1}",
                        diagnostics.keyword_candidates ?? 0,
                        diagnostics.semantic_candidates ?? 0,
                      )}
                    </p>
                  )}
                  <p>
                    {t(
                      "扫描 {0} ms，向量化 {1} ms，排序 {2} ms",
                      diagnostics.scan_ms,
                      diagnostics.embedding_ms,
                      diagnostics.ranking_ms,
                    )}
                  </p>
                  {diagnostics.rerank_status === "applied" && (
                    <p>{t("重排 {0} ms", diagnostics.rerank_ms ?? 0)}</p>
                  )}
                  {diagnostics.rerank_status === "fallback" && <p>{t("重排不可用，已使用初始排名。")}</p>}
                </details>
              )}
              {hits.length > 0 && (
                <List
                  size="small"
                  className="knowledge-hits"
                  dataSource={hits}
                  header={<Typography.Text strong>{t("命中")}</Typography.Text>}
                  renderItem={(hit, index) => (
                    <List.Item key={`${hit.document_id}-${hit.seq}`}>
                      <div>
                        <Space size={8}>
                          <Typography.Text strong>
                            #{index + 1} · {hit.document}
                          </Typography.Text>
                          <Typography.Text type="secondary">
                            {t("相关度")} {hit.score}
                          </Typography.Text>
                          {diagnostics?.hits?.[index]?.keyword_rank && (
                            <Typography.Text type="secondary">
                              {t("关键词排名 {0}", diagnostics.hits[index].keyword_rank)}
                            </Typography.Text>
                          )}
                          {diagnostics?.hits?.[index]?.semantic_rank && (
                            <Typography.Text type="secondary">
                              {t("向量排名 {0}", diagnostics.hits[index].semantic_rank)}
                            </Typography.Text>
                          )}
                          <Button size="small" disabled={searching || previewing} onClick={() => void openPassage(hit)}>
                            {t("查看上下文")}
                          </Button>
                        </Space>
                        <pre className="payload">{hit.text}</pre>
                        {passage?.hit === hit && (
                          <section aria-label={t("文档上下文")}>
                            {passage.items.map((item) => (
                              <div key={item.seq}>
                                <Typography.Text strong>
                                  {t("片段 {0}", item.seq)}
                                  {item.page_number && ` · ${t("第 {0} 页", item.page_number)}`}
                                  {item.seq === hit.seq && t(" · 命中")}
                                </Typography.Text>
                                <pre className="payload">{item.text}</pre>
                              </div>
                            ))}
                            <Button size="small" onClick={closePassage}>
                              {t("收起上下文")}
                            </Button>
                            <KnowledgeOriginal
                              baseId={baseId}
                              id={hit.document_id}
                              name={hit.document}
                              pageNumber={passage.items.find((item) => item.seq === hit.seq)?.page_number}
                            />
                          </section>
                        )}
                      </div>
                    </List.Item>
                  )}
                />
              )}
              {searched && !hits.length && (
                <Empty
                  image={Empty.PRESENTED_IMAGE_SIMPLE}
                  description={t("未找到相关片段。请检查文档是否可检索，或尝试原文关键词。")}
                />
              )}
            </section>
  );
}
