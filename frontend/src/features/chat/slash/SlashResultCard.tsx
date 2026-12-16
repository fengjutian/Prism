import {UnstyledButton} from "@prism/ui";
import {Disclosure, DisclosureSummary} from "@prism/ui";
import {usePreferences} from "../../../preferences/Preferences";
import {Card, Table} from "@prism/ui";
import {Terminal} from "lucide-react";
import type {SlashResult} from "../../../stores/chat";

function numberField(data: Record<string, unknown> | null, key: string): number | null {
  const value = data?.[key];
  return typeof value === "number" ? value : null;
}

function Metric({label, value}: {label: string; value: string}) {
  return (
    <div className="slash-card-metric">
      <span>{label}</span>
      <b>{value}</b>
    </div>
  );
}

/** `/memory` 的结构化结果：一条记忆一行。 */
interface MemoryRow {
  id?: string;
  content?: string;
  scope?: string;
  tags?: string[];
  created_at?: string | null;
}

function memoryRows(data: Record<string, unknown> | null): MemoryRow[] | null {
  const rows = data?.memories;
  if (!Array.isArray(rows)) return null;
  return rows.filter(
    (item): item is MemoryRow => typeof item === "object" && item !== null && !Array.isArray(item),
  );
}

function shortTime(value: string | null): string {
  return value ? value.replace("T", " ").slice(0, 19) : "—";
}

/**
 * 服务端斜杠命令的结果卡片。
 *
 * 正文（`content`）永远显示；结构化数据只对认识的命令做专门排版，
 * 其余落到可折叠的 JSON——新增命令不用改前端也不会丢信息。
 *
 * 它**不是会话消息**：不写进 `messages` 表，也不出现在下一轮的上下文里
 * （见 docs/features/conversations/slash-commands.md §3.2）。
 */
export function SlashResultCard({card, onRemove}: {card: SlashResult; onRemove?: (id: string) => void}) {
  const {t, language} = usePreferences();
  const data = card.data;
  const compact = card.command === "/compact";
  const status = card.command === "/status";
  const memories = card.command === "/memory" ? memoryRows(data) : null;

  const before = numberField(data, "before_chars");
  const after = numberField(data, "after_chars");
  const saved = numberField(data, "saved_chars");
  const covered = numberField(data, "covered_messages");
  const run = data?.run as Record<string, unknown> | null | undefined;

  return (
    <Card
      className={`slash-card slash-card-${card.command.replace("/", "")}`}
      title={
        <span className="slash-card-title">
          <span className="slash-card-icon" aria-hidden="true">
            <Terminal size={14} />
          </span>
          <b>{t(card.title)}</b>
          <code>{card.command}</code>
          <time dateTime={card.createdAt}>{new Date(card.createdAt).toLocaleTimeString(language)}</time>
        </span>
      }
      extra={
        onRemove && (
          <UnstyledButton
            type="button"
            className="slash-card-close"
            aria-label={t("关闭卡片")}
            title={t("关闭卡片")}
            onClick={() => onRemove(card.id)}
          >
            ×
          </UnstyledButton>
        )
      }
    >
      <p className="slash-card-content">{card.content}</p>

      {compact && before !== null && after !== null && (
        <div className="slash-card-metrics">
          <Metric label={t("压缩前")} value={`${before} ${t("字符")}`} />
          <Metric label={t("压缩后")} value={`${after} ${t("字符")}`} />
          <Metric label={t("节省")} value={`${saved ?? 0} ${t("字符")}`} />
          <Metric label={t("已覆盖")} value={`${covered ?? 0} ${t("条消息")}`} />
        </div>
      )}

      {status && run && (
        <div className="slash-card-metrics">
          <Metric label={t("状态")} value={String(run.status ?? "—")} />
          <Metric label={t("模型")} value={String(run.model ?? "—")} />
          <Metric
            label={t("耗时")}
            value={typeof run.duration_ms === "number" ? `${run.duration_ms} ms` : "—"}
          />
          <Metric
            label={t("输入 / 输出 token")}
            value={
              run.prompt_tokens === null && run.completion_tokens === null
                ? t("未上报")
                : `${run.prompt_tokens ?? 0} / ${run.completion_tokens ?? 0}`
            }
          />
        </div>
      )}

      {memories && memories.length > 0 && (
        <Table<MemoryRow>
          rowKey={(row) => row.id ?? row.content ?? ""}
          size="small"
          aria-label={t("长期记忆")}
          columns={[
            {title: t("内容"), dataIndex: "content", ellipsis: true},
            {title: t("范围"), dataIndex: "scope", width: 80},
            {
              title: t("标签"),
              dataIndex: "tags",
              width: 140,
              render: (value: unknown) =>
                Array.isArray(value) && value.length ? value.map((item) => String(item)).join("、") : "—",
            },
            {
              title: t("时间"),
              dataIndex: "created_at",
              width: 170,
              render: (value: unknown) => shortTime(typeof value === "string" ? value : null),
            },
          ]}
          dataSource={memories}
        />
      )}

      {data && !compact && !status && !memories && (
        <Disclosure className="slash-card-raw">
          <DisclosureSummary>{t("结构化数据")}</DisclosureSummary>
          <pre>{JSON.stringify(data, null, 2)}</pre>
        </Disclosure>
      )}
    </Card>
  );
}
