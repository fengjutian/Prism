import {useVirtualizer} from "@tanstack/react-virtual";
import {Check, ExternalLink, FileText, X} from "lucide-react";
import {useEffect, useRef, type ReactNode} from "react";
import {Button} from "../form/button";
import {Select} from "../form/select";
import {Progress} from "../data/display";
import {cx} from "../internal/cx";

export function Markdown({children, className}: {children: string; className?: string}) {
  const blocks = children.split(/\n{2,}/);
  return (
    <div className={cx("ui-ai-markdown", className)}>
      {blocks.map((block, index) =>
        block.startsWith("```") ? (
          <pre key={`${index}-${block.slice(0, 8)}`}>
            <code>{block.replace(/^```\w*\n?|```$/g, "")}</code>
          </pre>
        ) : (
          <p key={`${index}-${block.slice(0, 8)}`}>
            {block
              .split(/(`[^`]+`)/g)
              .map((part) => (part.startsWith("`") ? <code key={part}>{part.slice(1, -1)}</code> : part))}
          </p>
        ),
      )}
    </div>
  );
}
export function Citation({
  index,
  title,
  href,
  excerpt,
}: {
  index: number | string;
  title?: ReactNode;
  href?: string;
  excerpt?: ReactNode;
}) {
  const content = (
    <>
      <sup>[{index}]</sup>
      {title && <span>{title}</span>}
      {href && <ExternalLink size={12} />}
    </>
  );
  return (
    <span className="ui-citation" title={typeof excerpt === "string" ? excerpt : undefined}>
      {href ? (
        <a href={href} target="_blank" rel="noreferrer">
          {content}
        </a>
      ) : (
        content
      )}
    </span>
  );
}
export function CitationList({
  items,
  title = "Sources",
  className,
}: {
  items: {key?: string; title?: ReactNode; href?: string; excerpt?: ReactNode}[];
  title?: ReactNode;
  className?: string;
}) {
  if (!items.length) return null;
  return (
    <section className={cx("ui-citation-list", className)}>
      <strong>{title}</strong>
      <ol>
        {items.map(({key, ...item}, index) => (
          <li key={key ?? item.href ?? index}>
            <Citation index={index + 1} {...item} />
          </li>
        ))}
      </ol>
    </section>
  );
}
export function ApprovalCard({
  title,
  description,
  risk,
  details,
  loading,
  onApprove,
  onReject,
}: {
  title: ReactNode;
  description?: ReactNode;
  risk?: "low" | "medium" | "high";
  details?: ReactNode;
  loading?: boolean;
  onApprove?: () => void;
  onReject?: () => void;
}) {
  return (
    <section className={cx("ui-approval-card", risk && `is-${risk}`)}>
      <header>
        <strong>{title}</strong>
        {risk && <span>{risk}</span>}
      </header>
      {description && <p>{description}</p>}
      {details && <div className="ui-approval-details">{details}</div>}
      <footer>
        <Button icon={<X size={14} />} disabled={loading} onClick={onReject}>
          Reject
        </Button>
        <Button type="primary" icon={<Check size={14} />} loading={loading} onClick={onApprove}>
          Approve
        </Button>
      </footer>
    </section>
  );
}
export function ArtifactPreview({
  title,
  type,
  children,
  actions,
  onOpen,
}: {
  title: ReactNode;
  type?: ReactNode;
  children?: ReactNode;
  actions?: ReactNode;
  onOpen?: () => void;
}) {
  return (
    <section className="ui-artifact-preview">
      <header>
        <FileText size={16} />
        <strong>{title}</strong>
        {type && <small>{type}</small>}
        <div>{actions}</div>
      </header>
      <div className="ui-artifact-body">{children}</div>
      {onOpen && (
        <Button type="link" onClick={onOpen}>
          Open artifact
        </Button>
      )}
    </section>
  );
}
export function TokenUsage({
  used,
  limit,
  label = "Context",
  cost,
}: {
  used: number;
  limit: number;
  label?: ReactNode;
  cost?: ReactNode;
}) {
  const percent = limit > 0 ? Math.min(100, Math.round((used / limit) * 100)) : 0;
  return (
    <div className="ui-token-usage">
      <div>
        <span>{label}</span>
        <strong>
          {used.toLocaleString()} / {limit.toLocaleString()}
        </strong>
      </div>
      <Progress percent={percent} />
      {cost && <small>{cost}</small>}
    </div>
  );
}
type SelectorItem = {value: string; label: ReactNode; disabled?: boolean};
function EntitySelector({
  value,
  onChange,
  items,
  placeholder,
  label,
}: {
  value?: string;
  onChange?: (value: string) => void;
  items: SelectorItem[];
  placeholder: string;
  label: string;
}) {
  return (
    <Select value={value} onChange={onChange} options={items} placeholder={placeholder} aria-label={label} />
  );
}
export function ModelSelector(
  props: Omit<Parameters<typeof EntitySelector>[0], "placeholder" | "label"> & {placeholder?: string},
) {
  return <EntitySelector {...props} placeholder={props.placeholder ?? "Select model"} label="Model" />;
}
export function AgentSelector(
  props: Omit<Parameters<typeof EntitySelector>[0], "placeholder" | "label"> & {placeholder?: string},
) {
  return <EntitySelector {...props} placeholder={props.placeholder ?? "Select agent"} label="Agent" />;
}
export function VirtualMessageList<T>({
  items,
  renderItem,
  estimateSize = 96,
  height = 520,
  followOutput,
}: {
  items: T[];
  renderItem: (item: T, index: number) => ReactNode;
  estimateSize?: number;
  height?: number;
  followOutput?: boolean;
}) {
  const parentRef = useRef<HTMLDivElement>(null);
  const virtualizer = useVirtualizer({
    count: items.length,
    getScrollElement: () => parentRef.current,
    estimateSize: () => estimateSize,
    overscan: 6,
  });
  useEffect(() => {
    if (followOutput && items.length) virtualizer.scrollToIndex(items.length - 1, {align: "end"});
  }, [followOutput, items.length, virtualizer]);
  return (
    <div ref={parentRef} className="ui-virtual-messages" style={{height, overflow: "auto"}}>
      <div style={{height: virtualizer.getTotalSize(), position: "relative"}}>
        {virtualizer.getVirtualItems().map((row) => (
          <div
            key={row.key}
            ref={virtualizer.measureElement}
            data-index={row.index}
            style={{position: "absolute", transform: `translateY(${row.start}px)`, width: "100%"}}
          >
            {renderItem(items[row.index], row.index)}
          </div>
        ))}
      </div>
    </div>
  );
}
export function useAutoScroll<T extends HTMLElement>(dependency: unknown, enabled = true) {
  const ref = useRef<T>(null);
  // biome-ignore lint/correctness/useExhaustiveDependencies: callers explicitly choose the stream dependency.
  useEffect(() => {
    if (enabled && ref.current) ref.current.scrollTo({top: ref.current.scrollHeight, behavior: "smooth"});
  }, [dependency, enabled]);
  return ref;
}
