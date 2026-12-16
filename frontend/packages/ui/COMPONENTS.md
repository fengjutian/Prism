# Prism UI component catalog

All components are imported from `@prism/ui`.

## Data and forms

- `DataTable`: table toolbar with search, refresh, export and custom actions; all `Table` capabilities remain available.
- `Form`, `FormItem`, `useFormContext`: controlled field values, synchronous/asynchronous validation and accessible errors.
- `DatePicker`, `TimePicker`, `DateTimePicker`, `DateRangePicker`: locale-friendly native date inputs.
- `Tree`: controlled selection, expansion and checking.
- `Upload`: click and drag-and-drop selection, size validation and rejection callbacks.

## Overlays and feedback

- `Popover`: controlled or uncontrolled anchored content.
- `ContextMenu`: Base UI context menu with icons, descriptions and shortcuts.
- `CommandMenu`: searchable command palette, usable inline or from a trigger.
- `toast`: `success`, `info`, `warning`, `error` and `show` methods.
- `notification`: titled notification variants. Both imperative APIs require an ancestor `UIApp`.

## Page composition

- `PageHeader`: title, description, breadcrumb and actions.
- `FilterBar`: filter controls with a separate action area.
- `ActionBar`: alignment and optional sticky behavior.

## AI experiences

- `MessageList`, `MessageBubble`
- `PromptInput`, `StreamingText`, `useStreamingText`, `ThinkingIndicator`
- `ToolCallCard`, `ContextChip`, `RunStatus`, `ExecutionTimeline`

The AI components are presentation and interaction primitives. Markdown parsing, model calls, tool execution and application state remain outside `@prism/ui`.
