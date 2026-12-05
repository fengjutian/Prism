import {useState} from "react";
import {Button, Card, Empty, Input, List, Tag, Typography} from "../../shared/ui/kit";
import {api, type SearchHit} from "../../api";
import {usePreferences} from "../../preferences/Preferences";

const groups = [
  {kind: "agent", label: "Agent"},
  {kind: "conversation", label: "会话"},
  {kind: "message", label: "消息"},
  {kind: "memory", label: "长期记忆"},
  {kind: "document", label: "知识库文档"},
  {kind: "artifact", label: "产物"},
] as const;

export function SearchPanel({
  onOpen,
  onError,
}: {
  onOpen: (hit: SearchHit) => Promise<void>;
  onError: (error: unknown) => void;
}) {
  const {t} = usePreferences();
  const [query, setQuery] = useState("");
  const [result, setResult] = useState<{query: string; hits: SearchHit[]} | null>(null);
  const [busy, setBusy] = useState(false);
  const [opening, setOpening] = useState(false);

  async function search() {
    const keyword = query.trim();
    if (keyword.length < 2 || busy || opening) return;
    setResult(null);
    setBusy(true);
    try {
      setResult({query: keyword, hits: await api.searchWorkspace(keyword)});
    } catch (error) {
      onError(error);
    } finally {
      setBusy(false);
    }
  }

  async function open(hit: SearchHit) {
    if (opening || busy) return;
    setOpening(true);
    try {
      await onOpen(hit);
    } catch (error) {
      onError(error);
    } finally {
      setOpening(false);
    }
  }

  return (
    <section className="workspace-page" aria-label={t("工作区搜索")}>
      <Card size="small">
        <Typography.Paragraph type="secondary">
          {t("搜索 Agent、会话、消息、记忆、文档和产物")}
        </Typography.Paragraph>
        <Input.Search
          id="workspace-search"
          size="large"
          allowClear
          maxLength={100}
          value={query}
          placeholder={t("输入至少 2 个字符")}
          enterButton={t(busy ? "搜索中…" : "搜索")}
          loading={busy}
          onChange={(event) => setQuery(event.target.value)}
          onSearch={() => void search()}
        />
      </Card>

      {result && (
        <Card
          size="small"
          title={t("「{0}」的搜索结果", result.query)}
          extra={<Tag>{result.hits.length}</Tag>}
        >
          {!result.hits.length ? (
            <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t("未找到匹配结果。")} />
          ) : (
            groups.map((group) => {
              const hits = result.hits.filter((hit) => hit.kind === group.kind);
              if (!hits.length) return null;
              return (
                <div key={group.kind} className="search-group">
                  <Typography.Title level={5}>{t(group.label)}</Typography.Title>
                  <List
                    size="small"
                    loading={opening}
                    dataSource={hits}
                    renderItem={(hit) => (
                      <List.Item>
                        <Button
                          type="link"
                          className="search-hit"
                          disabled={opening}
                          onClick={() => void open(hit)}
                        >
                          {hit.title && <Typography.Text strong>{hit.title}</Typography.Text>}
                          {hit.excerpt && <Typography.Text type="secondary">{hit.excerpt}</Typography.Text>}
                        </Button>
                      </List.Item>
                    )}
                  />
                </div>
              );
            })
          )}
        </Card>
      )}
    </section>
  );
}
