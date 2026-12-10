import {useEffect, useRef, useState} from "react";
import {api, sendMessageStream} from "../../api";
import type {Translate} from "../../preferences/translator";

interface PreviewMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  tools?: string[];
}

export function useStudioPreview({
  agentId,
  dirty,
  t,
  handleError,
  onCompleted,
}: {
  agentId?: string;
  dirty: boolean;
  t: Translate;
  handleError: (error: unknown) => void;
  onCompleted: () => void;
}) {
  const [previewMessages, setPreviewMessages] = useState<PreviewMessage[]>([]);
  const [previewInput, setPreviewInput] = useState("");
  const [previewText, setPreviewText] = useState("");
  const [previewTools, setPreviewTools] = useState<string[]>([]);
  const [previewBusy, setPreviewBusy] = useState(false);
  const [previewError, setPreviewError] = useState("");
  const previewConversation = useRef<string | null>(null);
  const previewToolsRef = useRef<string[]>([]);
  const previewScroll = useRef<HTMLDivElement | null>(null);

  // biome-ignore lint/correctness/useExhaustiveDependencies: Each Agent owns a separate preview conversation.
  useEffect(() => {
    previewConversation.current = null;
    previewToolsRef.current = [];
    setPreviewMessages([]);
    setPreviewInput("");
    setPreviewText("");
    setPreviewTools([]);
    setPreviewError("");
  }, [agentId]);

  // biome-ignore lint/correctness/useExhaustiveDependencies: 预览消息变化时贴底，效果体内无需读取
  useEffect(() => {
    const node = previewScroll.current;
    if (node) node.scrollTop = node.scrollHeight;
  }, [previewMessages, previewText]);

  function resetPreview() {
    previewConversation.current = null;
    previewToolsRef.current = [];
    setPreviewMessages([]);
    setPreviewText("");
    setPreviewTools([]);
    setPreviewError("");
  }

  async function sendPreview() {
    const content = previewInput.trim();
    if (!content || !agentId || previewBusy) return;
    if (dirty) {
      setPreviewError(t("有未保存改动：预览会使用已保存的配置。"));
    } else setPreviewError("");
    const userMessage: PreviewMessage = {id: `local-user-${Date.now()}`, role: "user", content};
    setPreviewMessages((items) => [...items, userMessage]);
    setPreviewInput("");
    setPreviewText("");
    setPreviewTools([]);
    previewToolsRef.current = [];
    setPreviewBusy(true);
    try {
      if (!previewConversation.current) {
        const conversation = await api.createConversation(agentId, "craft");
        previewConversation.current = conversation.id;
      }
      await sendMessageStream(previewConversation.current, content, {
        onDelta: (text) => setPreviewText((current) => current + text),
        onToolCall: (tool) => {
          previewToolsRef.current = [...previewToolsRef.current, tool];
          setPreviewTools(previewToolsRef.current);
        },
        onToolResult: (tool, status) => {
          previewToolsRef.current = [...previewToolsRef.current, `${tool}:${status}`];
          setPreviewTools(previewToolsRef.current);
        },
        onCompleted: (payload) => {
          setPreviewMessages((items) => [
            ...items,
            {
              id: payload.assistant_message.id,
              role: "assistant",
              content: payload.assistant_message.content,
              tools: previewToolsRef.current.length ? [...previewToolsRef.current] : undefined,
            },
          ]);
          onCompleted();
        },
        onApprovalRequired: (_approvalId, tool) => {
          setPreviewError(t("工具 {0} 需要人工审批，可在「审批」页处理后继续。", tool));
        },
        onError: (code, detail) => {
          setPreviewError(`${code}: ${detail}`);
        },
      });
    } catch (error) {
      handleError(error);
    } finally {
      setPreviewBusy(false);
      setPreviewText("");
    }
  }

  return {
    previewMessages,
    previewInput,
    setPreviewInput,
    previewText,
    previewTools,
    previewBusy,
    previewError,
    previewScroll,
    resetPreview,
    sendPreview,
  };
}
