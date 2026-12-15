import {Button, Card, Collapse, Empty, Input, Space, Spin} from "@ui/kit";
import {useEffect, useState} from "react";
import {useSearchParams} from "react-router-dom";
import {ApiError, api} from "../../api";
import {usePreferences} from "../../preferences/Preferences";
import {time} from "../../shared/format";
import {useUi} from "../../stores/ui";
import type {Page, RunEvent} from "../../types";

const PAGE_SIZE = 50;

export default function RunLogsPage() {
  const [params] = useSearchParams();
  const initialId = params.get("id") ?? "";
  return <RunLogs key={initialId} initialId={initialId} />;
}

function RunLogs({initialId}: {initialId: string}) {
  const {t, language} = usePreferences();
  const handleError = useUi((state) => state.handle);
  const [runId, setRunId] = useState(initialId);
  const [eventType, setEventType] = useState("");
  const [query, setQuery] = useState({runId: initialId, eventType: "", offset: 0});
  const [page, setPage] = useState<Page<RunEvent> | null>(null);
  const [loading, setLoading] = useState(true);
  const [missingEndpoint, setMissingEndpoint] = useState(false);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setMissingEndpoint(false);
    void api.runLogs({...query, limit: PAGE_SIZE}).then(
      (result) => {
        if (!active) return;
        setPage(result);
        setLoading(false);
      },
      (error) => {
        if (!active) return;
        setPage(null);
        setLoading(false);
        if (error instanceof ApiError && error.status === 404) setMissingEndpoint(true);
        else handleError(error);
      },
    );
    return () => {
      active = false;
    };
  }, [query, handleError]);

  const search = () => setQuery({runId: runId.trim(), eventType: eventType.trim(), offset: 0});

  return (
    <div className="workspace-page run-logs-page">
      <Card title={t("运行日志")}>
        <Space wrap>
          <Input
            aria-label={t("运行 ID 或请求 ID")}
            placeholder={t("运行 ID 或请求 ID")}
            value={runId}
            onChange={(event) => setRunId(event.target.value)}
            onPressEnter={search}
          />
          <Input
            aria-label={t("事件类型")}
            placeholder={t("事件类型")}
            value={eventType}
            onChange={(event) => setEventType(event.target.value)}
            onPressEnter={search}
          />
          <Button type="primary" onClick={search}>
            {t("搜索")}
          </Button>
          <Button onClick={() => setQuery({...query})}>{t("刷新")}</Button>
        </Space>
        {loading ? (
          <Spin />
        ) : page?.items.length ? (
          <Collapse
            items={page.items.map((event) => ({
              key: event.id,
              label: (
                <Space wrap>
                  {time(event.created_at, language)} <strong>{event.type}</strong>
                  <code>{event.run_id}</code> <span>#{event.seq}</span>
                </Space>
              ),
              children: (
                <pre style={{whiteSpace: "pre-wrap", overflowWrap: "anywhere"}}>
                  {JSON.stringify(event.payload, null, 2)}
                </pre>
              ),
            }))}
          />
        ) : (
          <Empty
            description={t(
              missingEndpoint
                ? "当前后端未加载运行日志接口，请更新或重启后端后刷新。"
                : !page
                  ? "运行日志加载失败，请重试。"
                  : query.runId.startsWith("req_")
                    ? "未找到与此请求 ID 关联的运行事件。仅输出到后端终端的日志无法在此查询。"
                    : "没有符合条件的运行事件。",
            )}
          />
        )}
        {page && (
          <Space>
            <Button
              disabled={loading || query.offset === 0}
              onClick={() => setQuery({...query, offset: Math.max(0, query.offset - PAGE_SIZE)})}
            >
              {t("上一页")}
            </Button>
            <span>
              {page.total ? query.offset + 1 : 0}–{Math.min(query.offset + PAGE_SIZE, page.total)} /{" "}
              {page.total}
            </span>
            <Button
              disabled={loading || query.offset + PAGE_SIZE >= page.total}
              onClick={() => setQuery({...query, offset: query.offset + PAGE_SIZE})}
            >
              {t("下一页")}
            </Button>
          </Space>
        )}
      </Card>
    </div>
  );
}
