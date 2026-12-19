import {useEffect, useLayoutEffect, useRef, useState} from "react";
import {ChatPanel} from "../../features/chat/ChatPanel";
import {useActiveAgent, useWorkspace} from "../../stores/workspace";
import {useChat} from "../../stores/chat";
import type {KnowledgeDocumentMetadata} from "../../types";

export function ChatPage() {
  const starting = useRef(false);
  const taskStarting = useRef(false);
  const [draftMode, setDraftMode] = useState<"ask" | "plan" | "craft">("craft");
  // 还没有会话时在输入框上选的模型/知识库：随第一条消息一起落到新建的会话上。
  const [draftModel, setDraftModel] = useState("");
  const [draftKnowledgeBases, setDraftKnowledgeBases] = useState<string[]>([]);
  const [draftKnowledgeFilters, setDraftKnowledgeFilters] = useState<KnowledgeDocumentMetadata>({});
  const [preparing, setPreparing] = useState(false);
  const [approvals, setApprovals] = useState<Record<string, string | undefined>>({});
  const activeAgent = useActiveAgent();
  const conversations = useChat((state) => state.conversations);
  const conversation = useChat((state) => state.conversation);
  const messages = useChat((state) => state.messages);
  const messagesLoading = useChat((state) => state.messagesLoading);
  const input = useChat((state) => state.input);
  const busy = useChat((state) => state.busy);
  const pendingText = useChat((state) => state.pendingText);
  const streamText = useChat((state) => state.streamText);
  const streamReasoning = useChat((state) => state.streamReasoning);
  const streamTools = useChat((state) => state.streamTools);
  const streamLogs = useChat((state) => state.streamLogs);
  const loadedAgentId = useChat((state) => state.loadedAgentId);
  const load = useChat((state) => state.load);
  const open = useChat((state) => state.open);
  const create = useChat((state) => state.create);
  const remove = useChat((state) => state.remove);
  const send = useChat((state) => state.send);
  const fork = useChat((state) => state.fork);
  const changeMode = useChat((state) => state.changeMode);
  const changeModel = useChat((state) => state.changeModel);
  const changeKnowledgeBases = useChat((state) => state.changeKnowledgeBases);
  const changeKnowledgeFilters = useChat((state) => state.changeKnowledgeFilters);
  const setInput = useChat((state) => state.setInput);
  const pendingPrompt = useChat((state) => state.pendingPrompt);

  useLayoutEffect(() => {
    if (activeAgent && loadedAgentId !== activeAgent.id) void load(activeAgent.id);
  }, [activeAgent, loadedAgentId, load]);

  useEffect(() => {
    if (!pendingPrompt || !activeAgent || loadedAgentId !== activeAgent.id || messagesLoading) return;
    if (conversation) {
      if (taskStarting.current) return;
      taskStarting.current = true;
      const prompt = pendingPrompt;
      void create("craft")
        .then(() => {
          setInput(prompt);
          useChat.getState().setPendingPrompt("");
        })
        .finally(() => {
          taskStarting.current = false;
        });
      return;
    }
    setInput(pendingPrompt);
    useChat.getState().setPendingPrompt("");
  }, [activeAgent, conversation, create, loadedAgentId, messagesLoading, pendingPrompt, setInput]);

  return (
    <ChatPanel
      activeAgent={activeAgent}
      conversations={conversations}
      conversation={conversation}
      messages={messages}
      input={input}
      busy={busy}
      preparing={preparing}
      mode={
        conversation?.mode === "ask" || conversation?.mode === "plan"
          ? conversation.mode
          : conversation
            ? "craft"
            : draftMode
      }
      approvalId={conversation ? approvals[conversation.id] : undefined}
      pendingText={pendingText}
      streamText={streamText}
      streamReasoning={streamReasoning}
      streamTools={streamTools}
      streamLogs={streamLogs}
      addConversation={() =>
        create(draftMode, {
          model: draftModel,
          knowledge_base_ids: draftKnowledgeBases,
          knowledge_filters: draftKnowledgeFilters,
        })
      }
      deleteConversation={remove}
      openConversation={(target) => void open(target)}
      forkCurrent={() => void fork()}
      changeMode={async (mode) => {
        if (starting.current || busy) return;
        if (!conversation) {
          setDraftMode(mode);
          return;
        }
        starting.current = true;
        setPreparing(true);
        try {
          await changeMode(mode);
        } finally {
          starting.current = false;
          setPreparing(false);
        }
      }}
      setInput={setInput}
      changeModel={changeModel}
      changeKnowledgeBases={changeKnowledgeBases}
      changeKnowledgeFilters={async (filters) => {
        if (starting.current || busy) return;
        starting.current = true;
        setPreparing(true);
        try {
          await changeKnowledgeFilters(filters);
        } finally {
          starting.current = false;
          setPreparing(false);
        }
      }}
      draftModel={draftModel}
      changeDraftModel={setDraftModel}
      draftKnowledgeBaseIds={draftKnowledgeBases}
      changeDraftKnowledgeBases={setDraftKnowledgeBases}
      draftKnowledgeFilters={draftKnowledgeFilters}
      changeDraftKnowledgeFilters={setDraftKnowledgeFilters}
      send={async (files, artifactIds, replayText) => {
        if (starting.current || !activeAgent) return false;
        if (!useChat.getState().conversation) {
          starting.current = true;
          setPreparing(true);
          try {
            await create(draftMode, {
              model: draftModel,
              knowledge_base_ids: draftKnowledgeBases,
              knowledge_filters: draftKnowledgeFilters,
            });
          } finally {
            starting.current = false;
            setPreparing(false);
          }
        }
        const target = useChat.getState().conversation;
        if (useWorkspace.getState().activeAgentId !== activeAgent.id || target?.agent_id !== activeAgent.id)
          return false;
        if (useChat.getState().busy) return false;
        setApprovals((current) => ({...current, [target.id]: undefined}));
        return await send(files, {
          artifactIds,
          replayText,
          onApprovalRequired: (_tool, id) => {
            setApprovals((current) => ({...current, [target.id]: id}));
          },
        });
      }}
    />
  );
}
