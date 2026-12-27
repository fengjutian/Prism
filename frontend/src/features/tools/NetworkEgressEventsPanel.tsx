import {Button, Empty, Inline, Input, List, Tag, Text} from "@prism/ui";
import {useEffect, useState} from "react";
import {api} from "../../api";
import {subscribeNetworkEvents} from "../../client/networkEventsStream";
import {usePreferences} from "../../preferences/Preferences";
import {time} from "../../shared/format";
import type {NetworkEgressEvent} from "../../types";

interface Filters {
  host: string;
  toolName: string;
  runId: string;
}

const EMPTY_FILTERS: Filters = {host: "", toolName: "", runId: ""};

export function NetworkEgressEventsPanel({
  active,
  onError,
}: {
  active: boolean;
  onError: (error: unknown) => void;
}) {
  const {t, language} = usePreferences();
  const [events, setEvents] = useState<NetworkEgressEvent[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [reloadToken, setReloadToken] = useState(0);
  const [draft, setDraft] = useState<Filters>(EMPTY_FILTERS);
  const [applied, setApplied] = useState<Filters>(EMPTY_FILTERS);

  useEffect(() => {
    if (!active) return;
    // 按钮递增 token 触发重新加载；token 本身只作为 effect 的依赖。
    void reloadToken;
    let stale = false;
    setLoading(true);
    api
      .networkEgressEvents({
        limit: 50,
        host: applied.host.trim() || undefined,
        tool_name: applied.toolName.trim() || undefined,
        run_id: applied.runId.trim() || undefined,
      })
      .then((page) => {
        if (!stale) {
          setEvents(page.items);
          setTotal(page.total);
        }
      })
      .catch((error) => {
        if (!stale) onError(error);
      })
      .finally(() => {
        if (!stale) setLoading(false);
      });
    return () => {
      stale = true;
    };
  }, [active, reloadToken, applied, onError]);

  useEffect(() => {
    if (!active) return;
    void reloadToken;
    void applied;
    return subscribeNetworkEvents(
      {
        onEvent: (event) =>
          setEvents((current) =>
            current.some((item) => item.id === event.id) ? current : [event, ...current],
          ),
        onError,
      },
      {
        host: applied.host.trim() || undefined,
        toolName: applied.toolName.trim() || undefined,
        runId: applied.runId.trim() || undefined,
      },
    );
  }, [active, reloadToken, applied, onError]);

  async function loadMore() {
    if (loadingMore || events.length >= total) return;
    setLoadingMore(true);
    try {
      const page = await api.networkEgressEvents({
        limit: 50,
        offset: events.length,
        host: applied.host.trim() || undefined,
        tool_name: applied.toolName.trim() || undefined,
        run_id: applied.runId.trim() || undefined,
      });
      setEvents((current) => {
        const seen = new Set(current.map((item) => item.id));
        return [...current, ...page.items.filter((item) => !seen.has(item.id))];
      });
      setTotal(page.total);
    } catch (error) {
      onError(error);
    } finally {
      setLoadingMore(false);
    }
  }

  return (
    <>
      <Inline wrap style={{marginBottom: 10}}>
        <Input
          value={draft.host}
          onChange={(event) => setDraft({...draft, host: event.target.value})}
          placeholder={t("主机，例如 denied.example")}
          style={{width: 220}}
          allowClear
        />
        <Input
          value={draft.toolName}
          onChange={(event) => setDraft({...draft, toolName: event.target.value})}
          placeholder={t("工具名，例如 echo")}
          style={{width: 180}}
          allowClear
        />
        <Input
          value={draft.runId}
          onChange={(event) => setDraft({...draft, runId: event.target.value})}
          placeholder={t("运行 ID 或请求 ID")}
          style={{width: 220}}
          allowClear
        />
        <Button size="small" onClick={() => setApplied({...draft})}>
          {t("筛选")}
        </Button>
        <Button
          size="small"
          onClick={() => {
            setDraft(EMPTY_FILTERS);
            setApplied(EMPTY_FILTERS);
          }}
        >
          {t("清除筛选")}
        </Button>
        <Button size="small" loading={loading} onClick={() => setReloadToken((value) => value + 1)}>
          {t("刷新")}
        </Button>
      </Inline>
      <List
        size="small"
        loading={loading}
        dataSource={events}
        locale={{
          emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t("暂无网络拒绝事件。")} />,
        }}
        renderItem={(event) => (
          <List.Item key={event.id}>
            <List.Item.Meta
              title={
                <Inline size={6} wrap>
                  <Text code>{`${event.host ?? "-"}:${event.port ?? "-"}`}</Text>
                  <Tag>{`${event.protocol ?? ""} ${event.method ?? ""}`.trim()}</Tag>
                  <Text type="secondary">{event.tool_name ? `tool:${event.tool_name}` : ""}</Text>
                </Inline>
              }
              description={[
                event.reason ?? "",
                event.job_id ? `${t("任务 ID")} ${event.job_id}` : "",
                event.run_id ?? "",
                time(event.event_time || event.created_at, language),
              ]
                .filter(Boolean)
                .join(" · ")}
            />
          </List.Item>
        )}
      />
      {events.length < total ? (
        <div style={{marginTop: 10, textAlign: "center"}}>
          <Button size="small" loading={loadingMore} onClick={() => void loadMore()}>
            {t("加载更多")}
          </Button>
        </div>
      ) : null}
    </>
  );
}
