import {BookPlus, Copy, Download, RotateCcw, Trash2} from "lucide-react";
import {useState} from "react";
import {api} from "../../../api";
import {useWordDownload} from "../useWordDownload";
import {usePreferences} from "../../../preferences/Preferences";
import {Button, Popconfirm} from "../../../shared/ui/kit";
import {Dialog} from "../../../shared/ui/controls";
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
  const [bases, setBases] = useState<KnowledgeBase[] | null>(null);
  const [baseId, setBaseId] = useState("");

  async function perform(action: () => Promise<void>) {
    setWorking(true);
    try {
      await action();
    } catch (error) {
      useUi.getState().setError(error instanceof Error ? error.message : t("操作失败"));
    } finally {
      setWorking(false);
    }
  }

  return (
    <div className="reply-actions">
      <Button
        type="text"
        size="small"
        icon={<Download size={14} />}
        disabled={working || !content.trim()}
        onClick={() =>
          void perform(async () => {
            await downloadWord(conversationId, id);
          })
        }
      >
        {t("导出 Word")}
      </Button>
      <Button
        type="text"
        size="small"
        icon={<Copy size={14} />}
        disabled={working}
        onClick={() =>
          void perform(async () => {
            await navigator.clipboard.writeText(content);
            useUi.getState().setNotice(t("已复制 Markdown"));
          })
        }
      >
        {t("复制")}
      </Button>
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
        onClick={() =>
          void perform(async () => {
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
          perform(async () => {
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
        <Button type="text" size="small" danger icon={<Trash2 size={14} />} disabled={busy || working}>
          {t("删除")}
        </Button>
      </Popconfirm>
      <Dialog
        open={bases !== null}
        onOpenChange={(open) => {
          if (!open && !working) setBases(null);
        }}
        closeDisabled={working}
        title={t("加入知识库")}
      >
        {bases?.length ? (
          <label>
            {t("目标知识库")}
            <select disabled={working} value={baseId} onChange={(event) => setBaseId(event.target.value)}>
              <option value="">{t("选择知识库")}</option>
              {bases.map((base) => (
                <option key={base.id} value={base.id}>
                  {base.name}
                </option>
              ))}
            </select>
          </label>
        ) : (
          <p>{t("暂无可选知识库")}</p>
        )}
        <Button
          type="primary"
          disabled={!baseId || working}
          onClick={() =>
            void perform(async () => {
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
      </Dialog>
    </div>
  );
}
