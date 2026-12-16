/** Curated adapters keep specialist libraries behind the Prism public boundary. */
export {
  Avatar as ChatAvatar,
  Message as ChatMessage,
  MessageInput as ChatMessageInput,
  TypingIndicator as ChatTypingIndicator,
} from "@chatscope/chat-ui-kit-react";
export {
  Background,
  Controls,
  Handle,
  MiniMap,
  Panel,
  Position,
  ReactFlow,
  ReactFlowProvider,
  useReactFlow,
} from "@xyflow/react";
export type {Connection, Edge, Node, NodeMouseHandler, NodeProps, NodeTypes, OnConnect} from "@xyflow/react";
export {
  default as MonacoEditor,
  DiffEditor as MonacoDiffEditor,
  loader as MonacoLoader,
} from "@monaco-editor/react";
