/**
 * 设计系统内部汇总入口，对外统一由 `@prism/ui` 导出。
 *
 * 组件实现按组拆分在 form / data / overlay / nav / layout / feedback，
 * 本文件只负责再导出与样式装配，业务代码不应直接引用该内部路径。
 */
import type {CSSProperties, ReactNode} from "react";
import "./tokens.css";
import "./kit.css";
import "./watermark.css";

/* ---------------- form ---------------- */
export {AutoComplete} from "./form/autocomplete";
export {Button, UnstyledButton} from "./form/button";
export type {ButtonProps} from "./form/button";
export {Checkbox} from "./form/checkbox";
export type {CheckboxProps} from "./form/checkbox";
export {CopyButton} from "./form/copyButton";
export type {CopyButtonProps} from "./form/copyButton";
export {Input} from "./form/input";
export type {InputProps} from "./form/input";
export {Select} from "./form/select";
export type {SelectProps} from "./form/select";
export {Slider} from "./form/slider";
export {Switch} from "./form/switch";
export type {SwitchProps} from "./form/switch";
export {RadioGroup, RadioGroupItem, Textarea} from "./form/radio";
export {Upload} from "./form/upload";
export type {UploadProps} from "./form/upload";
export {Calendar, DatePicker, DateRangePicker, DateTimePicker, TimePicker} from "./form/date";
export {
  Form,
  FormItem,
  FormList,
  getPath,
  jsonSchemaAdapter,
  setPath,
  useFormContext,
  zodAdapter,
} from "./form/form";
export type {FormItemProps, FormProps, SchemaAdapter} from "./form/form";
export {UploadQueue, createChunkedUploadRequest} from "./form/uploadQueue";
export type {UploadRequest, UploadTask} from "./form/uploadQueue";
export {DirectoryPicker, FilePicker, PathInput} from "./form/filePicker";
export type {FilePickerProps} from "./form/filePicker";

/* ---------------- data ---------------- */
export {Avatar, Empty} from "./data/empty";
export {Descriptions, Progress, Statistic} from "./data/display";
export type {DescriptionsItem} from "./data/display";
export {List} from "./data/list";
export type {ListItemProps} from "./data/list";
export {Skeleton, SkeletonText} from "./data/skeleton";
export type {SkeletonProps} from "./data/skeleton";
export {Spin} from "./data/spin";
export {Tag} from "./data/tag";
export type {TagColor} from "./data/tag";
export {Pagination, Table} from "./data/table";
export {DataTable} from "./data/dataTable";
export type {DataTableProps} from "./data/dataTable";
export {
  dataToCsv,
  dataToExcelHtml,
  downloadTable,
  downloadText,
  useDataTableRequest,
  useDataTableState,
} from "./data/dataTableTools";
export type {DataTableRequest, DataTableViewState} from "./data/dataTableTools";
export {Tree} from "./data/tree";
export type {TreeNode, TreeProps} from "./data/tree";
export {BasicTable} from "./data/simpleTable";
export {CodeBlock, DiffViewer, JsonViewer} from "./data/code";
export type {DiffLine} from "./data/code";
export {ImagePreview} from "./data/media";
export type {ColumnType, PaginationProps, TableColumnsType, TableProps} from "./data/table";

/* ---------------- overlay ---------------- */
export {confirmDialog} from "./overlay/confirm";
export type {ConfirmOptions} from "./overlay/confirm";
export {Drawer} from "./overlay/drawer";
export {Dropdown} from "./overlay/dropdown";
export {Modal} from "./overlay/modal";
export {Popconfirm} from "./overlay/popconfirm";
export {Tooltip} from "./overlay/tooltip";
export {CommandMenu, ContextMenu, Popover, PopoverPrimitive} from "./overlay/popover";
export type {CommandMenuProps, MenuCommand, PopoverProps} from "./overlay/popover";

/* ---------------- nav ---------------- */
export {Collapse} from "./nav/collapse";
export {Collapsible, CollapsibleContent, CollapsibleTrigger} from "./nav/collapsible";
export {Menu} from "./nav/menu";
export type {MenuItem} from "./nav/menu";
export {Tabs} from "./nav/tabs";
export type {TabItem} from "./nav/tabs";
export {Disclosure, DisclosureSummary} from "./nav/disclosure";

/* ---------------- layout ---------------- */
export {Card} from "./layout/card";
export {Grid} from "./layout/grid";
export {ActionBar, FilterBar, PageHeader} from "./layout/page";
export {Heading, Inline, Stack, Text} from "./layout/primitives";

/* ---------------- feedback ---------------- */
export {Alert} from "./feedback/alert";
export {App, UIApp} from "./feedback/app";
export {notification, toast} from "./feedback/toast";
export type {NotificationOptions, ToastKind, ToastOptions, ToastPlacement} from "./feedback/toast";

/* ---------------- AI ---------------- */
export {
  ContextChip,
  ExecutionTimeline,
  MessageBubble,
  MessageList,
  PromptInput,
  RunStatus,
  StreamingText,
  ThinkingIndicator,
  ToolCallCard,
  useStreamingText,
} from "./ai/components";
export {
  AgentSelector,
  ApprovalCard,
  ArtifactPreview,
  Citation,
  CitationList,
  Markdown,
  ModelSelector,
  TokenUsage,
  VirtualMessageList,
  useAutoScroll,
} from "./ai/advanced";
export {Markdown as RichMarkdown, parseMarkdown, safeUrl} from "./ai/markdown";
export type {MarkdownAlign, MarkdownBlock, MarkdownListItem} from "./ai/markdown";

/* ---------------- 文案 ---------------- */
export {enUS, UiLocaleProvider, zhCN} from "./internal/locale";
export type {UiLocale} from "./internal/locale";

/* ---------------- 公共类型 ---------------- */
export type {Option, Size} from "./internal/types";
export type {CSSProperties, ReactNode};
export * from "./adapters";
