import {Button, Card, Empty, Input, Modal, Pagination, Spin, Tag, UnstyledButton} from "@prism/ui";
import {Activity, ChevronRight, RefreshCw, Search, TerminalSquare} from "lucide-react";
import {useEffect, useState} from "react";
import {useSearchParams} from "react-router-dom";
import {ApiError, api} from "../../api";
import {usePreferences} from "../../preferences/Preferences";
import {time} from "../../shared/format";
import {useUi} from "../../stores/ui";
import type {Page, RunEvent} from "../../types";

const PAGE_SIZE = 50;

function eventTone(type: string): "success" | "error" | "processing" | "warning" | "default" {
  if (type.includes("failed") || type.includes("error")) return "error";
  if (type.includes("completed") || type.includes("succeeded")) return "success";
  if (type.includes("started") || type.includes("created")) return "processing";
  if (type.includes("approval") || type.includes("waiting")) return "warning";
  return "default";
}

function shortRunId(value: string) {
  return value.length > 24 ? `${value.slice(0, 12)}…${value.slice(-7)}` : value;
}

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
  const [selected, setSelected] = useState<RunEvent | null>(null);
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
      <Card className="run-logs-card">
        <header className="run-logs-heading">
          <div className="run-logs-heading-icon" aria-hidden="true">
            <TerminalSquare size={21} />
          </div>
          <div>
            <h2>{t("运行日志")}</h2>
            <p>{t("检索并查看每次运行产生的事件与原始载荷")}</p>
          </div>
          {page && !loading && (
            <div className="run-logs-total">
              <Activity size={15} />
              <span>{t("共 {0} 条事件", page.total)}</span>
            </div>
          )}
        </header>

        <div className="run-log-filters">
          <label className="run-log-filter run-log-filter-id">
            <span>{t("运行或请求 ID")}</span>
            <Input
              aria-label={t("运行 ID 或请求 ID")}
              placeholder="run_… / req_…"
              value={runId}
              onChange={(event) => setRunId(event.target.value)}
              onPressEnter={search}
            />
          </label>
          <label className="run-log-filter">
            <span>{t("事件类型")}</span>
            <Input
              aria-label={t("事件类型")}
              placeholder="run.started"
              value={eventType}
              onChange={(event) => setEventType(event.target.value)}
              onPressEnter={search}
            />
          </label>
          <div className="run-log-filter-actions">
            <Button type="primary" icon={<Search size={15} />} onClick={search}>
              {t("搜索")}
            </Button>
            <Button
              icon={<RefreshCw size={15} />}
              aria-label={t("刷新")}
              onClick={() => setQuery({...query})}
            >
              {t("刷新")}
            </Button>
          </div>
        </div>

        <div className="run-log-list-header" aria-hidden="true">
          <span>{t("时间")}</span>
          <span>{t("事件")}</span>
          <span>{t("运行 ID")}</span>
          <span>{t("序号")}</span>
        </div>
        {loading ? (
          <div className="run-log-loading">
            <Spin />
          </div>
        ) : page?.items.length ? (
          <div className="run-log-list">
            {page.items.map((event) => (
              <UnstyledButton
                key={event.id}
                className="run-log-row"
                aria-haspopup="dialog"
                onClick={() => setSelected(event)}
              >
                <time>{time(event.created_at, language)}</time>
                <Tag color={eventTone(event.type)} bordered={false}>
                  {event.type}
                </Tag>
                <code title={event.run_id}>{shortRunId(event.run_id)}</code>
                <span className="run-log-seq">
                  #{event.seq} <ChevronRight size={14} aria-hidden="true" />
                </span>
              </UnstyledButton>
            ))}
          </div>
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
          <Pagination
            className="run-log-pagination"
            current={Math.floor(query.offset / PAGE_SIZE) + 1}
            pageSize={PAGE_SIZE}
            pageSizeOptions={[PAGE_SIZE]}
            total={page.total}
            showTotal={(total) => t("共 {0} 条", total)}
            onChange={(current) => {
              if (!loading) setQuery({...query, offset: (current - 1) * PAGE_SIZE});
            }}
          />
        )}
      </Card>
      <Modal
        open={!!selected}
        title={t("事件详情")}
        width="min(760px, 94vw)"
        footer={null}
        onCancel={() => setSelected(null)}
      >
        {selected && (
          <>
            <dl className="run-log-details">
              <dt>{t("事件类型")}</dt>
              <dd>
                <Tag color={eventTone(selected.type)}>{selected.type}</Tag>
              </dd>
              <dt>{t("时间")}</dt>
              <dd>
                <time dateTime={selected.created_at}>{time(selected.created_at, language)}</time>
              </dd>
              <dt>{t("序号")}</dt>
              <dd>#{selected.seq}</dd>
              <dt>{t("运行 ID")}</dt>
              <dd>
                <code>{selected.run_id}</code>
              </dd>
              <dt>{t("事件 ID")}</dt>
              <dd>
                <code>{selected.id}</code>
              </dd>
            </dl>
            <div className="run-log-payload">
              <div>{t("事件载荷")}</div>
              <pre>{JSON.stringify(selected.payload, null, 2)}</pre>
            </div>
          </>
        )}
      </Modal>
    </div>
  );
}
