import {BookPlus, Download, RotateCcw, Trash2} from "lucide-react";
import {useState} from "react";
import {api} from "../../../api";
import {useWordDownload} from "../useWordDownload";
import {usePreferences} from "../../../preferences/Preferences";
import {CopyButton, Button, Popconfirm} from "@prism/ui";
import {Modal, Select} from "@prism/ui";
import {useChat} from "../../../stores/chat";
import {useUi} from "../../../stores/ui";
import type {KnowledgeBase} from "../../../types";

export function ReplyActions({
  conversationId,
  id,
  content,
  prompt,
  busy,
}: {
  conversationId: string;
  id: string;
  content: string;
  prompt?: string;
  busy: boolean;
}) {
  const {t} = usePreferences();
  const downloadWord = useWordDownload();
  const [working, setWorking] = useState(false);
  const [pending, setPending] = useState("");
  const [bases, setBases] = useState<KnowledgeBase[] | null>(null);
  const [baseId, setBaseId] = useState("");

  async function perform(key: string, action: () => Promise<void>) {
    setWorking(true);
    setPending(key);
    try {
      await action();
    } catch (error) {
      useUi.getState().setError(error instanceof Error ? error.message : t("操作失败"));
    } finally {
      setWorking(false);
      setPending("");
    }
  }

  return (
    <div className="reply-actions">
      <Button
        type="text"
        size="small"
        icon={<Download size={14} />}
        disabled={working || !content.trim()}
        loading={pending === "download"}
        onClick={() =>
          void perform("download", async () => {
            await downloadWord(conversationId, id);
          })
        }
      >
        {t("导出 Word")}
      </Button>
      <CopyButton
        value={content}
        label={t("复制")}
        size="small"
        disabled={working}
        onCopied={() => useUi.getState().setNotice(t("已复制 Markdown"))}
      />
      <Button
        type="text"
        size="small"
        icon={<RotateCcw size={14} />}
        disabled={busy || working || !prompt?.trim()}
        title={t("重新发送原问题，并在当前会话末尾生成新回复")}
        onClick={() => {
          if (prompt?.trim() && useChat.getState().conversation?.id === conversationId) {
            void useChat.getState().send([], {replayText: prompt});
          }
        }}
      >
        {t("重新请求")}
      </Button>
      <Button
        type="text"
        size="small"
        icon={<BookPlus size={14} />}
        disabled={working || !content.trim()}
        loading={pending === "knowledge"}
        onClick={() =>
          void perform("knowledge", async () => {
            const result = await api.knowledgeBases();
            setBaseId("");
            setBases(result.items);
          })
        }
      >
        {t("加入知识库")}
      </Button>
      <Popconfirm
        title={t("永久删除这条助手回复？")}
        onConfirm={() =>
          perform("delete", async () => {
            const state = useChat.getState();
            if (state.busy || state.conversation?.id !== conversationId) return;
            await api.deleteAssistantMessage(conversationId, id);
            useChat.setState((current) =>
              current.conversation?.id === conversationId
                ? {messages: current.messages.filter((message) => message.id !== id)}
                : {},
            );
            useUi.getState().setNotice(t("已删除回复"));
          })
        }
      >
        <Button
          type="text"
          size="small"
          danger
          icon={<Trash2 size={14} />}
          disabled={busy || working}
          loading={pending === "delete"}
        >
          {t("删除")}
        </Button>
      </Popconfirm>
      <Modal
        footer={null}
        open={bases !== null}
        onOpenChange={(open) => {
          if (!open && !working) setBases(null);
        }}
        closeDisabled={working}
        title={t("加入知识库")}
      >
        <div className="ui-dialog-form">
          {bases?.length ? (
            <label>
              {t("目标知识库")}
              <Select
                disabled={working}
                value={baseId}
                label={t("目标知识库")}
                onChange={setBaseId}
                options={[
                  {value: "", label: t("选择知识库")},
                  ...bases.map((base) => ({value: base.id, label: base.name})),
                ]}
              />
            </label>
          ) : (
            <p className="muted">{t("暂无可选知识库")}</p>
          )}
          <div className="ui-dialog-actions">
            <Button disabled={working} onClick={() => setBases(null)}>
              {t("取消")}
            </Button>
            <Button
              variant="primary"
              disabled={!baseId || working}
              loading={pending === "save"}
              onClick={() =>
                void perform("save", async () => {
                  await api.uploadKnowledgeDocument(
                    baseId,
                    new File([content], `reply-${id}.md`, {type: "text/markdown"}),
                  );
                  setBases(null);
                  useUi.getState().setNotice(t("已提交知识库导入"));
                })
              }
            >
              {t("保存")}
            </Button>
          </div>
        </div>
      </Modal>
    </div>
  );
}
