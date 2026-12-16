import {useCallback, useEffect, useState} from "react";
import {Alert, Button, Drawer, Empty, Input, Popconfirm, Space, Tag, Typography} from "@prism/ui";
import {History, RotateCcw, Save} from "lucide-react";
import {api} from "../../../api";
import type {Conversation, ConversationVersion} from "../../../types";
import {usePreferences} from "../../../preferences/Preferences";
import {time} from "../../../shared/format";
import {RunTimings} from "./RunTimings";
import {ResumeWork} from "../ResumeWork";

const SOURCE_LABEL: Record<string, string> = {auto: "自动", manual: "手动", fork: "分叉"};

/**
 * 会话历史版本。
 *
 * **恢复不会覆写当前会话**：服务端拿快照复制出一个新会话，前端直接切过去。
 * 这样「历史即真相」不被破坏，误点恢复也不会丢东西。
 */
export function ConversationHistory({
  conversationId,
  open,
  onOpenChange,
  onRestored,
  onError,
  resume,
  sending,
}: {
  conversationId: string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onRestored: (conversation: Conversation) => void;
  onError: (error: unknown) => void;
  resume?: (text: string) => Promise<boolean>;
  sending?: boolean;
}) {
  const {t, language} = usePreferences();
  const [versions, setVersions] = useState<ConversationVersion[]>([]);
  const [loading, setLoading] = useState(false);
  const [label, setLabel] = useState("");
  const [busy, setBusy] = useState(false);

  const reload = useCallback(async () => {
    setLoading(true);
    try {
      setVersions((await api.conversationVersions(conversationId)).items);
    } catch (error) {
      onError(error);
    } finally {
      setLoading(false);
    }
  }, [conversationId, onError]);

  useEffect(() => {
    if (open) void reload();
  }, [open, reload]);

  async function snapshot() {
    setBusy(true);
    try {
      await api.createConversationVersion(conversationId, label.trim() || undefined);
      setLabel("");
      await reload();
    } catch (error) {
      onError(error);
    } finally {
      setBusy(false);
    }
  }

  async function restore(version: number) {
    setBusy(true);
    try {
      const result = await api.restoreConversationVersion(conversationId, version);
      onRestored(result.conversation);
      onOpenChange(false);
    } catch (error) {
      onError(error);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Drawer
      open={open}
      onClose={() => onOpenChange(false)}
      width={460}
      title={
        <Space size={8}>
          <History size={16} />
          {t("会话历史")}
        </Space>
      }
    >
      <div className="conversation-history">
        {open && <RunTimings key={conversationId} id={conversationId} />}
        {open && resume && (
          <ResumeWork
            key={conversationId}
            id={conversationId}
            disabled={!!sending}
            send={async (text) => {
              const sent = await resume(text);
              if (sent) onOpenChange(false);
              return sent;
            }}
          />
        )}
        <Alert type="info" showIcon message={t("每轮对话后自动存一版；恢复会新建一个会话，原会话不变。")} />
        <div className="conversation-history-save">
          <Input
            value={label}
            onChange={(event) => setLabel(event.target.value)}
            placeholder={t("版本备注（可选）")}
            maxLength={120}
          />
          <Button type="primary" icon={<Save size={15} />} loading={busy} onClick={() => void snapshot()}>
            {t("保存当前版本")}
          </Button>
        </div>

        {loading ? (
          <div role="status" className="muted">
            {t("加载中…")}
          </div>
        ) : versions.length === 0 ? (
          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t("还没有历史版本。")} />
        ) : (
          <ul className="conversation-history-list">
            {versions.map((item) => (
              <li key={item.id}>
                <div className="conversation-history-meta">
                  <b>v{item.version}</b>
                  <Tag>{t(SOURCE_LABEL[item.source] ?? item.source)}</Tag>
                  {item.label && <span className="conversation-history-label">{item.label}</span>}
                  <time>{time(item.created_at, language)}</time>
                  <span className="muted">{t("{0} 条消息", item.message_count)}</span>
                </div>
                <Popconfirm
                  title={t("恢复到 v{0}？", item.version)}
                  description={t("会新建一个会话，当前会话不会被修改。")}
                  onConfirm={() => void restore(item.version)}
                >
                  <Button size="small" icon={<RotateCcw size={14} />} disabled={busy}>
                    {t("恢复")}
                  </Button>
                </Popconfirm>
              </li>
            ))}
          </ul>
        )}
        <Typography.Paragraph type="secondary" style={{marginTop: 12}}>
          {t("只保留最近若干版，更早的会自动清理。")}
        </Typography.Paragraph>
      </div>
    </Drawer>
  );
}
