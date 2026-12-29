import {UnstyledButton} from "@prism/ui";
import {useCallback, useEffect, useRef, useState} from "react";
import {ArrowLeftRight, Plus, Search, Trash2} from "lucide-react";
import {Button, Modal, Input, BasicTable} from "@prism/ui";
import {Tooltip, Descriptions, Drawer, Pagination, Spin} from "@prism/ui";
import {api} from "../../api";
import type {Agent, Memory as MemoryRow, MemoryDetail} from "../../types";
import {time} from "../../shared/format";
import {usePreferences} from "../../preferences/Preferences";

const PAGE_SIZE = 20;

/** 表格里只要「哪一天、几点」，秒和年份不占列宽；完整时间放 title。 */
function stamp(iso: string, locale: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleString(locale, {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  });
}

export function MemoryList({
  agents,
  canWrite,
  scope,
  reloadKey,
  initialFocus,
  onError,
  onChanged,
  onScope,
  onCreate,
  onTransfer,
}: {
  agents: Agent[];
  canWrite: boolean;
  scope: string;
  reloadKey: number;
  initialFocus: MemoryRow | null;
  onError: (err: unknown) => void;
  onChanged: () => void;
  onScope: (agentId: string) => void;
  onCreate: () => void;
  onTransfer: () => void;
}) {
  const {t, language} = usePreferences();
  const [items, setItems] = useState<MemoryRow[]>([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [query, setQuery] = useState("");
  const [applied, setApplied] = useState("");
  const [loading, setLoading] = useState(true);
  const latestRequest = useRef(0);
  const [busy, setBusy] = useState(false);
  const [focused, setFocused] = useState(initialFocus);
  const [detail, setDetail] = useState<MemoryDetail | null>(null);
  const [confirming, setConfirming] = useState<MemoryRow | null>(null);
  const shown = focused ? [focused, ...items.filter((item) => item.id !== focused.id)] : items;
  const agentNames = new Map(agents.map((agent) => [agent.id, agent.name]));

  const reload = useCallback(
    async (q: string, nextOffset = 0) => {
      const request = ++latestRequest.current;
      setLoading(true);
      try {
        const page = await api.memories(q || undefined, PAGE_SIZE, nextOffset, scope || undefined);
        if (request !== latestRequest.current) return;
        setItems(page.items);
        setTotal(page.total);
        setOffset(nextOffset);
      } catch (err) {
        if (request === latestRequest.current) onError(err);
      } finally {
        if (request === latestRequest.current) setLoading(false);
      }
    },
    [scope, onError],
  );

  // 范围、关键词、外部刷新都会回到第一页。
  // biome-ignore lint/correctness/useExhaustiveDependencies: reloadKey 是外部刷新信号，effect 里不直接读
  useEffect(() => {
    void reload(applied, 0);
  }, [reload, applied, reloadKey]);

  // 输入即过滤，但等用户停手再打接口。
  useEffect(() => {
    const timer = window.setTimeout(() => setApplied(query.trim()), 300);
    return () => window.clearTimeout(timer);
  }, [query]);

  useEffect(() => setFocused(initialFocus), [initialFocus]);

  async function openDetail(item: MemoryRow) {
    try {
      setDetail(await api.memoryDetail(item.id));
    } catch (err) {
      onError(err);
    }
  }

  async function remove(item: MemoryRow | null) {
    if (!item || busy) return;
    setBusy(true);
    try {
      await api.deleteMemory(item.id);
      if (focused?.id === item.id) setFocused(null);
      setConfirming(null);
      // 删掉本页最后一条时回退一页，避免停在空白页上。
      const lastOnPage = shown.length === 1 && offset > 0;
      await reload(applied, lastOnPage ? Math.max(0, offset - PAGE_SIZE) : offset);
      onChanged();
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <p className="memory-lead">
        {t(
          "Agent 运行时按关键词相关度挑几条注入上下文（最多 5 条，不是语义检索）。这里删掉的记忆不会再被注入。",
        )}
      </p>
      <div className="memory-toolbar">
        <form
          className="memory-search"
          onSubmit={(event) => {
            event.preventDefault();
            setApplied(query.trim());
          }}
        >
          <Input
            type="search"
            value={query}
            prefix={<Search size={16} aria-hidden="true" />}
            aria-label={t("按内容过滤")}
            placeholder={t("按内容过滤")}
            onChange={(event) => setQuery(event.target.value)}
          />
        </form>
        <div className="memory-actions">
          <span className="memory-count">{t("共 {0} 条", total)}</span>
          {canWrite && (
            <Button onClick={onTransfer}>
              <ArrowLeftRight className="workspace-tab-icon" aria-hidden="true" />
              {t("Agent 记忆迁移")}
            </Button>
          )}
          <Button variant="primary" onClick={onCreate}>
            <Plus className="workspace-tab-icon" aria-hidden="true" />
            {t("记一条")}
          </Button>
        </div>
      </div>
      <div className="memory-table-wrap">
        <BasicTable aria-label={t("长期记忆")} aria-busy={loading}>
          <colgroup>
            <col />
            <col className="memory-col-scope" />
            <col className="memory-col-time" />
            <col className="memory-col-actions" />
          </colgroup>
          <thead>
            <tr>
              {["内容", "范围", "时间", "操作"].map((label) => (
                <th key={label} scope="col">
                  {t(label)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody inert={loading}>
            {shown.map((item) => (
              <tr key={item.id} className={focused?.id === item.id ? "memory-match" : undefined}>
                <td>
                  <div className="memory-content-text">
                    {focused?.id === item.id && <span className="memory-hit">{t("搜索命中")}</span>}
                    {item.content}
                  </div>
                </td>
                <td>
                  {item.agent_id ? (
                    <Tooltip title={t("只看这个 Agent 的记忆")}>
                      <UnstyledButton
                        type="button"
                        className="memory-scope-chip"
                        onClick={() => onScope(item.agent_id as string)}
                      >
                        {agentNames.get(item.agent_id) ?? t("Agent")}
                      </UnstyledButton>
                    </Tooltip>
                  ) : (
                    <span className="memory-scope-chip">{t("租户")}</span>
                  )}
                </td>
                <td>
                  <Tooltip title={time(item.created_at, language)}>
                    <span className="memory-time">{stamp(item.created_at, language)}</span>
                  </Tooltip>
                </td>
                <td>
                  <div className="memory-row-actions">
                    <Button variant="link" disabled={busy} onClick={() => void openDetail(item)}>
                      {t("详情")}
                    </Button>
                    {canWrite && (
                      <Button
                        variant="danger"
                        className="memory-delete"
                        disabled={busy}
                        aria-label={t("删除")}
                        title={t("删除")}
                        onClick={() => setConfirming(item)}
                      >
                        <Trash2 size={16} aria-hidden="true" />
                      </Button>
                    )}
                  </div>
                </td>
              </tr>
            ))}
            {!shown.length && !loading && (
              <tr>
                <td colSpan={4}>
                  {applied
                    ? t("没有匹配「{0}」的记忆。", applied)
                    : t("还没有记忆。点「记一条」把值得跨回合记住的事实写下来。")}
                </td>
              </tr>
            )}
          </tbody>
        </BasicTable>
        {loading && (
          <div className="memory-table-loading">
            <Spin /> {t("加载中…")}
          </div>
        )}
      </div>
      <Pagination
        className="memory-pager"
        current={Math.floor(offset / PAGE_SIZE) + 1}
        pageSize={PAGE_SIZE}
        pageSizeOptions={[PAGE_SIZE]}
        total={total}
        showTotal={(count) => t("共 {0} 条", count)}
        onChange={(page) => {
          if (!loading) void reload(applied, (page - 1) * PAGE_SIZE);
        }}
      />
      <Modal
        footer={null}
        open={Boolean(confirming)}
        title={t("删除这条记忆？")}
        closeLabel={t("关闭")}
        closeDisabled={busy}
        onOpenChange={(open) => {
          if (!open && !busy) setConfirming(null);
        }}
      >
        <p className="muted">{t("删除后它不会再进入任何 Agent 的上下文，也无法恢复。")}</p>
        <p className="memory-confirm-content">{confirming?.content}</p>
        <div className="ui-dialog-actions">
          <Button disabled={busy} onClick={() => setConfirming(null)}>
            {t("取消")}
          </Button>
          <Button variant="primary" disabled={busy} onClick={() => void remove(confirming)}>
            {t("删除")}
          </Button>
        </div>
      </Modal>
      <Drawer open={Boolean(detail)} title={t("记忆详情")} onClose={() => setDetail(null)} width={520}>
        {detail && (
          <>
            <Descriptions
              column={1}
              items={[
                {key: "content", label: t("断言"), children: detail.content},
                {key: "quote", label: t("来源原话"), children: detail.quote || "—"},
                {key: "scope", label: t("范围"), children: detail.agent_id ? "Agent" : t("租户")},
                {key: "confidence", label: t("置信度"), children: detail.confidence || "—"},
                {key: "importance", label: t("重要度"), children: detail.importance || "—"},
                {key: "sensitivity", label: t("数据级别"), children: detail.sensitivity || "—"},
                {key: "time", label: t("时间"), children: time(detail.created_at, language)},
              ]}
            />
            <h4>{t("来源证据")}</h4>
            {!detail.evidence.length && (
              <p className="muted">{t("没有可追溯的原始事件（人工写入或旧数据）。")}</p>
            )}
            {detail.evidence.map((event) => (
              <article key={event.id} className="memory-candidate">
                <p className="memory-candidate-quote">{event.content}</p>
                <small className="muted">
                  {event.event_type} · {time(event.timestamp, language)}
                </small>
              </article>
            ))}
          </>
        )}
      </Drawer>
    </>
  );
}
