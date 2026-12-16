import {ChevronRight, LoaderCircle} from "lucide-react";
import {useState, type ReactNode} from "react";
import {Checkbox} from "../form/checkbox";
import {cx} from "../internal/cx";

export type TreeNode = {
  key: string;
  title: ReactNode;
  icon?: ReactNode;
  disabled?: boolean;
  children?: TreeNode[];
};
export type TreeProps = {
  treeData: TreeNode[];
  selectedKeys?: string[];
  defaultExpandedKeys?: string[];
  expandedKeys?: string[];
  checkedKeys?: string[];
  halfCheckedKeys?: string[];
  checkable?: boolean;
  onSelect?: (keys: string[], node: TreeNode) => void;
  onExpand?: (keys: string[]) => void;
  onCheck?: (keys: string[]) => void;
  loadData?: (node: TreeNode) => Promise<void>;
  draggable?: boolean;
  onDrop?: (info: {dragKey: string; dropKey: string}) => void;
  virtual?: {height: number};
  className?: string;
};
export function Tree({
  treeData,
  selectedKeys = [],
  defaultExpandedKeys = [],
  expandedKeys,
  checkedKeys = [],
  halfCheckedKeys = [],
  checkable,
  onSelect,
  onExpand,
  onCheck,
  loadData,
  draggable,
  onDrop,
  virtual,
  className,
}: TreeProps) {
  const [localExpanded, setLocalExpanded] = useState(defaultExpandedKeys);
  const [loadingKeys, setLoadingKeys] = useState<string[]>([]);
  const [dragKey, setDragKey] = useState<string | null>(null);
  const open = expandedKeys ?? localExpanded;
  const setOpen = (next: string[]) => {
    if (expandedKeys === undefined) setLocalExpanded(next);
    onExpand?.(next);
  };
  const render = (nodes: TreeNode[], level: number): ReactNode =>
    nodes.map((node) => {
      const expanded = open.includes(node.key);
      const selected = selectedKeys.includes(node.key);
      const checked = checkedKeys.includes(node.key);
      const toggle = async () => {
        if (!expanded && loadData && node.children == null) {
          setLoadingKeys((keys) => [...keys, node.key]);
          try {
            await loadData(node);
          } finally {
            setLoadingKeys((keys) => keys.filter((key) => key !== node.key));
          }
        }
        setOpen(expanded ? open.filter((key) => key !== node.key) : [...open, node.key]);
      };
      return (
        <div
          key={node.key}
          role="treeitem"
          aria-expanded={node.children ? expanded : undefined}
          aria-selected={selected}
          className={cx("ui-tree-node", selected && "is-selected")}
          tabIndex={node.disabled ? -1 : 0}
          draggable={draggable && !node.disabled}
          onDragStart={() => setDragKey(node.key)}
          onDragOver={(event) => {
            if (draggable) event.preventDefault();
          }}
          onDrop={() => {
            if (dragKey && dragKey !== node.key) onDrop?.({dragKey, dropKey: node.key});
            setDragKey(null);
          }}
          onKeyDown={(event) => {
            if (event.key === "ArrowRight" && !expanded) void toggle();
            if (event.key === "ArrowLeft" && expanded) void toggle();
            if (event.key === "Enter" || event.key === " ") onSelect?.([node.key], node);
          }}
        >
          <div className="ui-tree-row" style={{paddingInlineStart: level * 18}}>
            {node.children ? (
              <button
                type="button"
                className="ui-tree-toggle"
                aria-label={expanded ? "Collapse" : "Expand"}
                onClick={toggle}
              >
                {loadingKeys.includes(node.key) ? (
                  <LoaderCircle size={14} className="ui-spin-icon" />
                ) : (
                  <ChevronRight size={14} className={expanded ? "is-open" : undefined} />
                )}
              </button>
            ) : (
              <span className="ui-tree-spacer" />
            )}
            {checkable && (
              <Checkbox
                checked={checked}
                indeterminate={halfCheckedKeys.includes(node.key)}
                disabled={node.disabled}
                onCheckedChange={(next) =>
                  onCheck?.(next ? [...checkedKeys, node.key] : checkedKeys.filter((key) => key !== node.key))
                }
              />
            )}
            {node.icon}
            <button
              type="button"
              className="ui-tree-label"
              disabled={node.disabled}
              onClick={() => onSelect?.([node.key], node)}
            >
              {node.title}
            </button>
          </div>
          {node.children && expanded && <div role="group">{render(node.children, level + 1)}</div>}
        </div>
      );
    });
  return (
    <div
      role="tree"
      className={cx("ui-tree", className)}
      style={virtual ? {maxHeight: virtual.height, overflow: "auto"} : undefined}
    >
      {render(treeData, 0)}
    </div>
  );
}
