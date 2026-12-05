import {Textarea as ShadTextarea} from "../../shared/ui/shadcn";
import {useCallback, useEffect, useState} from "react";
import {ArrowLeftRight, Plus, Save} from "lucide-react";
import {Button, Dialog, Input, Select, Table} from "../../shared/ui/controls";
import {Descriptions, Drawer} from "../../shared/ui/kit";
import {api} from "../../api";
import type {Agent, Me, Memory as MemoryRow, MemoryDetail} from "../../types";
import {time} from "../../shared/format";
import {MemoryTransfer} from "./MemoryTransfer";
import {MemoryPolicy} from "./MemoryPolicy";
import {MemoryReview} from "./MemoryReview";
import {MemoryMcpAccess} from "./MemoryMcpAccess";
import {MemoryLayers} from "./MemoryLayers";
import {usePreferences} from "../../preferences/Preferences";

export function MemoryPanel({
  agents,
  me,
  onError,
  initialFocus,
}: {
  agents: Agent[];
  me: Me | null;
  onError: (err: unknown) => void;
  initialFocus: MemoryRow | null;
}) {
  const [dialog, setDialog] = useState<"create" | "transfer" | null>(null);
  const {t, language} = usePreferences();
  const [items, setItems] = useState<MemoryRow[]>([]);
  const [content, setContent] = useState("");
  const [scope, setScope] = useState("");
  const [query, setQuery] = useState("");
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [focused, setFocused] = useState(initialFocus);
  const [stats, setStats] = useState<{atoms: number; candidates: number; raw_events: number} | null>(null);
  const [detail, setDetail] = useState<MemoryDetail | null>(null);
  const [offset, setOffset] = useState(0);
  const [total, setTotal] = useState(0);
  const shown = focused ? [focused, ...items.filter((item) => item.id !== focused.id)] : items;

  const reload = useCallback(
    async (q?: string, nextOffset = 0) => {
      try {
        const [page, nextStats] = await Promise.all([api.memories(q, 20, nextOffset), api.memoryStats()]);
        setItems(page.items);
        setTotal(page.total);
        setOffset(nextOffset);
        setStats(nextStats);
      } catch (err) {
        onError(err);
      } finally {
        setLoading(false);
      }
    },
    [onError],
  );

  useEffect(() => {
    void reload();
  }, [reload]);

  async function add() {
    if (!content.trim() || busy) return;
    setBusy(true);
    try {
      await api.createMemory({content: content.trim(), agent_id: scope || undefined});
      setContent("");
      setDialog(null);
      await reload(query || undefined);
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  async function openDetail(item: MemoryRow) {
    try {
      setDetail(await api.memoryDetail(item.id));
    } catch (err) {
      onError(err);
    }
  }

  async function remove(item: MemoryRow) {
    setBusy(true);
    try {
      await api.deleteMemory(item.id);
      if (focused?.id === item.id) setFocused(null);
      await reload(query || undefined);
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="workspace-page memory-page">
      <section className="knowledge-list-panel" aria-label={t("长期记忆")}>
        <div className="memory-toolbar">
          <form
            className="memory-search-form"
            onSubmit={(event) => {
              event.preventDefault();
              setFocused(null);
              void reload(query.trim() || undefined, 0);
            }}
          >
            <Input
              type="search"
              value={query}
              aria-label={t("按关键词过滤")}
              placeholder={t("按关键词过滤")}
              onChange={(event) => setQuery(event.target.value)}
            />
            <Button type="submit">{t("检索")}</Button>
          </form>
          <div className="memory-actions">
            <span className="muted">
              {t("共")} {shown.length} {t("条")}
            </span>
            {stats && (
              <span className="muted">
                {t("原子")} {stats.atoms} · {t("待审")} {stats.candidates} · {t("证据")} {stats.raw_events}
              </span>
            )}
            {me?.permissions.includes("write:agents") && (
              <Button onClick={() => setDialog("transfer")}>
                <ArrowLeftRight className="workspace-tab-icon" aria-hidden="true" />
                {t("Agent 记忆迁移")}
              </Button>
            )}
            <Button variant="primary" onClick={() => setDialog("create")}>
              <Plus className="workspace-tab-icon" aria-hidden="true" />
              {t("记一条")}
            </Button>
          </div>
        </div>
        <Table aria-label={t("长期记忆")} aria-busy={loading}>
          <thead>
            <tr>
              {["内容", "范围", "时间", "操作"].map((label) => (
                <th key={label} scope="col">
                  {t(label)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {shown.map((item) => (
              <tr key={item.id} className={focused?.id === item.id ? "memory-match" : undefined}>
                <td>
                  {focused?.id === item.id && <strong>{t("搜索命中")} · </strong>}
                  {item.content}
                </td>
                <td>{item.agent_id ? "Agent" : t("租户")}</td>
                <td>{time(item.created_at, language)}</td>
                <td className="memory-row-actions">
                  <Button disabled={busy} onClick={() => void openDetail(item)}>
                    {t("详情")}
                  </Button>
                  <Button variant="danger" disabled={busy} onClick={() => void remove(item)}>
                    {t("删除")}
                  </Button>
                </td>
              </tr>
            ))}
            {!shown.length && (
              <tr>
                <td colSpan={4}>{t(loading ? "加载中…" : "还没有记忆。")}</td>
              </tr>
            )}
          </tbody>
        </Table>
        <div className="memory-pager">
          <span className="muted">
            {t("第 {0} / {1} 页", Math.floor(offset / 20) + 1, Math.max(1, Math.ceil(total / 20)))}
          </span>
          <Button
            disabled={offset <= 0 || loading}
            onClick={() => void reload(query.trim() || undefined, Math.max(0, offset - 20))}
          >
            {t("上一页")}
          </Button>
          <Button
            disabled={offset + 20 >= total || loading}
            onClick={() => void reload(query.trim() || undefined, offset + 20)}
          >
            {t("下一页")}
          </Button>
        </div>
        {me?.permissions.includes("write:agents") && (
          <MemoryReview agents={agents} onError={onError} onChanged={() => void reload(query || undefined)} />
        )}
        {me?.permissions.includes("write:agents") && <MemoryPolicy agents={agents} />}
        <MemoryLayers agents={agents} />
        <MemoryMcpAccess />
      </section>
      <Dialog
        open={dialog === "create"}
        title={t("记一条")}
        closeLabel={t("关闭")}
        closeDisabled={busy}
        onOpenChange={(open) => {
          if (!open && !busy) setDialog(null);
        }}
      >
        <form
          className="ui-dialog-form"
          onSubmit={(event) => {
            event.preventDefault();
            void add();
          }}
        >
          <label>
            {t("内容")}
            <ShadTextarea
              rows={4}
              value={content}
              className="ctl-input memory-content"
              placeholder={t("值得跨会话记住的事实，例如：项目统一使用深色主题")}
              onChange={(event) => setContent(event.target.value)}
              required
            />
          </label>
          <div className="memory-field">
            <span>{t("范围")}</span>
            <Select
              label={t("范围")}
              value={scope}
              onChange={setScope}
              options={[
                {value: "", label: t("租户级（所有 Agent 可见）")},
                ...agents.map((item) => ({value: item.id, label: item.name})),
              ]}
            />
          </div>
          <small className="muted">
            {t("运行时按词法相关度自动注入相关条目（最多 5 条）。这是关键词召回，不是语义检索。")}
          </small>
          <div className="ui-dialog-actions">
            <Button disabled={busy} onClick={() => setDialog(null)}>
              {t("取消")}
            </Button>
            <Button type="submit" variant="primary" disabled={busy || !content.trim()}>
              <Save className="workspace-tab-icon" aria-hidden="true" />
              {t("保存记忆")}
            </Button>
          </div>
        </form>
      </Dialog>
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
      {me?.permissions.includes("write:agents") && (
        <Dialog
          open={dialog === "transfer"}
          title={t("Agent 记忆迁移")}
          closeLabel={t("关闭")}
          onOpenChange={(open) => {
            if (!open) setDialog(null);
          }}
        >
          <MemoryTransfer
            agents={agents}
            onError={onError}
            onImported={() => void reload(query || undefined)}
          />
          <div className="ui-dialog-actions">
            <Button onClick={() => setDialog(null)}>{t("关闭")}</Button>
          </div>
        </Dialog>
      )}
    </div>
  );
}
