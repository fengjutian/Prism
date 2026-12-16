import {Bot, CheckCircle2, Circle, LoaderCircle, Wrench} from "lucide-react";
import {useEffect, useState, type ReactNode} from "react";
import {Button} from "../form/button";
import {Tag} from "../data/tag";
import {cx} from "../internal/cx";

export function MessageBubble({
  role,
  avatar,
  name,
  children,
  actions,
  status,
  className,
}: {
  role: "user" | "assistant" | "system" | "tool";
  avatar?: ReactNode;
  name?: ReactNode;
  children: ReactNode;
  actions?: ReactNode;
  status?: "sending" | "sent" | "error";
  className?: string;
}) {
  return (
    <article className={cx("ui-message", `ui-message-${role}`, className)}>
      {avatar && <div className="ui-message-avatar">{avatar}</div>}
      <div className="ui-message-main">
        {name && <header>{name}</header>}
        <div className="ui-message-content">{children}</div>
        {actions && <footer>{actions}</footer>}
        {status && <small className={`ui-message-status is-${status}`}>{status}</small>}
      </div>
    </article>
  );
}
export function MessageList({
  children,
  empty,
  className,
}: {
  children?: ReactNode;
  empty?: ReactNode;
  className?: string;
}) {
  return (
    <div className={cx("ui-message-list", className)} role="log" aria-live="polite">
      {children || empty}
    </div>
  );
}
export function PromptInput({
  value,
  onChange,
  onSubmit,
  placeholder = "Message…",
  disabled,
  loading,
  leading,
  actions,
}: {
  value: string;
  onChange: (value: string) => void;
  onSubmit: () => void;
  placeholder?: string;
  disabled?: boolean;
  loading?: boolean;
  leading?: ReactNode;
  actions?: ReactNode;
}) {
  return (
    <div className="ui-prompt-input">
      {leading}
      <textarea
        value={value}
        placeholder={placeholder}
        disabled={disabled}
        onChange={(event) => onChange(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === "Enter" && !event.shiftKey) {
            event.preventDefault();
            onSubmit();
          }
        }}
      />
      <div className="ui-prompt-actions">
        {actions}
        <Button type="primary" loading={loading} disabled={disabled || !value.trim()} onClick={onSubmit}>
          Send
        </Button>
      </div>
    </div>
  );
}
export function StreamingText({
  text,
  active = true,
  cursor = "▍",
}: {
  text: string;
  active?: boolean;
  cursor?: ReactNode;
}) {
  return (
    <span className="ui-streaming-text">
      {text}
      {active && (
        <span className="ui-streaming-cursor" aria-hidden="true">
          {cursor}
        </span>
      )}
    </span>
  );
}
export function ThinkingIndicator({label = "Thinking"}: {label?: ReactNode}) {
  return (
    <span className="ui-thinking" role="status">
      <LoaderCircle size={14} className="ui-spin-icon" />
      {label}
      <span aria-hidden="true">…</span>
    </span>
  );
}
export function ToolCallCard({
  name,
  status,
  input,
  output,
  actions,
}: {
  name: ReactNode;
  status: "pending" | "running" | "success" | "error";
  input?: ReactNode;
  output?: ReactNode;
  actions?: ReactNode;
}) {
  return (
    <section className={cx("ui-tool-call", `is-${status}`)}>
      <header>
        <Wrench size={15} />
        <strong>{name}</strong>
        <Tag color={status === "success" ? "success" : status === "error" ? "error" : "processing"}>
          {status}
        </Tag>
      </header>
      {input && (
        <div className="ui-tool-section">
          <small>Input</small>
          {input}
        </div>
      )}
      {output && (
        <div className="ui-tool-section">
          <small>Output</small>
          {output}
        </div>
      )}
      {actions && <footer>{actions}</footer>}
    </section>
  );
}
export function ContextChip({
  children,
  icon,
  onRemove,
}: {
  children: ReactNode;
  icon?: ReactNode;
  onRemove?: () => void;
}) {
  return (
    <span className="ui-context-chip">
      {icon}
      {children}
      {onRemove && (
        <button type="button" aria-label="Remove" onClick={onRemove}>
          ×
        </button>
      )}
    </span>
  );
}
export function RunStatus({
  status,
  label,
}: {
  status: "queued" | "running" | "success" | "error";
  label?: ReactNode;
}) {
  const Icon =
    status === "success"
      ? CheckCircle2
      : status === "running"
        ? LoaderCircle
        : status === "queued"
          ? Circle
          : Bot;
  return (
    <span className={cx("ui-run-status", `is-${status}`)}>
      <Icon size={14} className={status === "running" ? "ui-spin-icon" : undefined} />
      {label ?? status}
    </span>
  );
}
export function ExecutionTimeline({
  items,
}: {
  items: {
    key: string;
    title: ReactNode;
    description?: ReactNode;
    status?: "pending" | "running" | "success" | "error";
  }[];
}) {
  return (
    <ol className="ui-execution-timeline">
      {items.map((item) => (
        <li key={item.key} className={item.status ? `is-${item.status}` : undefined}>
          <span className="ui-timeline-dot" />
          <div>
            <strong>{item.title}</strong>
            {item.description && <p>{item.description}</p>}
          </div>
        </li>
      ))}
    </ol>
  );
}
export function useStreamingText(source: string, interval = 16) {
  const [visible, setVisible] = useState("");
  useEffect(() => {
    setVisible("");
    let index = 0;
    const timer = setInterval(() => {
      index += 1;
      setVisible(source.slice(0, index));
      if (index >= source.length) clearInterval(timer);
    }, interval);
    return () => clearInterval(timer);
  }, [source, interval]);
  return visible;
}
