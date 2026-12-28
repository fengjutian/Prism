import {Button, Drawer, Tooltip} from "@prism/ui";
import {ChevronUp, Ellipsis, Maximize, Minimize, SlidersHorizontal} from "lucide-react";
import {Children, isValidElement, type ReactNode, useEffect, useRef, useState} from "react";
import {isTauri} from "../../../desktop/runtime";
import {usePreferences} from "../../../preferences/Preferences";
import {useUi} from "../../../stores/ui";
import "./toolbar.css";
import {BrowserMonitor} from "../workspace/BrowserMonitor";

function iconAction(label: string, node: ReactNode) {
  return (
    <Tooltip title={label} openDelay={180}>
      <span className="toolbar-icon">{node}</span>
    </Tooltip>
  );
}
const names = [
  "专注",
  "阅读",
  "画布",
  "对话工具",
  "运行状态",
  "Agent 信息",
  "检查工具",
  "建议标题",
  "成果工作台",
  "历史",
  "分叉",
  "提炼记忆",
  "全屏",
];
const defaultOrder = [3, 4, 2, 0, 1, 12, 8, 9, 5, 6, 7, 10, 11];
const defaults = {
  order: defaultOrder,
  hidden: [] as number[],
  sessions: 240,
  canvas: 39,
  editor: 0,
  minimal: false,
};
function load(key: string) {
  try {
    const saved = JSON.parse(localStorage.getItem(key) ?? "null");
    // 旧版第 5 号工具是新建会话，移出工具栏后保留其余工具的排序和可见性。
    if (Array.isArray(saved?.order) && saved.order.length === 14 && Array.isArray(saved.hidden)) {
      const migrate = (ids: number[]) => ids.filter((id) => id !== 5).map((id) => (id > 5 ? id - 1 : id));
      saved.order = migrate(saved.order);
      saved.hidden = migrate(saved.hidden);
    }
    if (
      saved &&
      Array.isArray(saved.hidden) &&
      Array.isArray(saved.order) &&
      saved.order.length === names.length &&
      defaultOrder.every((i) => saved.order.includes(i))
    )
      return {...defaults, ...saved} as typeof defaults;
  } catch {}
  return defaults;
}
export function ChatToolbar({
  owner,
  children,
  agent,
  onCanvasWidth,
}: {
  owner?: string;
  children: ReactNode;
  agent?: string;
  onCanvasWidth?: (width: number) => void;
}) {
  const {t} = usePreferences();
  const key = "prism:layout:" + owner;
  const [prefs, set] = useState(() => load(key));
  useEffect(() => {
    onCanvasWidth?.(prefs.canvas);
  }, [prefs.canvas, onCanvasWidth]);
  const [open, settings] = useState(false);
  const [more, expand] = useState(false);
  const [width, measure] = useState(0);
  const root = useRef<HTMLDivElement>(null);
  const [full, fullscreen] = useState(false);
  async function toggle() {
    try {
      if (isTauri()) {
        const {getCurrentWindow} = await import("@tauri-apps/api/window");
        const win = getCurrentWindow();
        await win.setFullscreen(!(await win.isFullscreen()));
        fullscreen(await win.isFullscreen());
      } else if (document.fullscreenElement) await document.exitFullscreen();
      else await document.documentElement.requestFullscreen();
    } catch (e) {
      useUi.getState().setError(String(e));
    }
  }
  useEffect(() => {
    const head = root.current?.parentElement;
    const observer =
      typeof ResizeObserver === "undefined"
        ? null
        : new ResizeObserver((entries) => measure(entries[0]?.contentRect.width ?? 0));
    if (head) observer?.observe(head);
    function sync() {
      fullscreen(!!document.fullscreenElement);
    }
    document.addEventListener("fullscreenchange", sync);
    return () => {
      observer?.disconnect();
      document.removeEventListener("fullscreenchange", sync);
    };
  }, []);
  useEffect(() => {
    const parent = root.current?.closest<HTMLElement>(".chat-workspace");
    if (!parent) return;
    parent.classList.toggle("chat-minimal", prefs.minimal);
    parent.style.setProperty("--session-size", prefs.sessions + "px");
    if (prefs.editor) parent.style.setProperty("--editor-size", prefs.editor + "px");
    else parent.style.removeProperty("--editor-size");
    return () => {
      parent.classList.remove("chat-minimal");
      for (const name of ["--session-size", "--editor-size"]) parent.style.removeProperty(name);
    };
  }, [prefs]);
  function save(next: typeof prefs) {
    set(next);
    try {
      if (owner) localStorage.setItem(key, JSON.stringify(next));
    } catch {
      useUi.getState().setNotice(t("当前布局仅在本次使用中生效"));
    }
  }
  const nodes: ReactNode[] = [];
  Children.forEach(children, (node) => nodes.push(node));
  nodes.push(
    <Button
      size="small"
      icon={full ? <Minimize /> : <Maximize />}
      aria-pressed={full}
      onClick={() => void toggle()}
    >
      {full ? t("退出全屏") : t("全屏")}
    </Button>,
  );
  const order = prefs.order.filter((i) => !!nodes[i] && !prefs.hidden.includes(i));
  const workbench = 8;
  const pinWorkbench = !!agent && width >= 900 && !prefs.minimal && order.includes(workbench);
  const reserved = agent && width >= 900 ? 480 : 408;
  const count = prefs.minimal ? 1 : width ? Math.min(5, Math.max(1, Math.floor((width - reserved) / 38))) : 4;
  const visible = new Set(order.slice(0, count));
  if (pinWorkbench) visible.add(workbench);
  const overflow = order.length - visible.size + Number(!!agent && (prefs.minimal || width < 900));
  return (
    <div ref={root} className="chat-actions flexible-actions">
      {nodes.map((node, i) => (
        <div
          key={names[i]}
          style={{order: order.indexOf(i)}}
          hidden={!order.includes(i) || (!more && !visible.has(i))}
        >
          {!node || (i >= 3 && i <= 4)
            ? node
            : iconAction(
                isValidElement<{children?: ReactNode}>(node) && typeof node.props.children === "string"
                  ? node.props.children
                  : t(names[i]),
                node,
              )}
        </div>
      ))}
      {agent && (
        <div style={{order: 18}} hidden={!more && (prefs.minimal || width < 900)}>
          {iconAction(t("浏览器画面"), <BrowserMonitor key={agent} agent={agent} />)}
        </div>
      )}
      {overflow > 0 && (
        <div style={{order: 20}}>
          {iconAction(
            more ? t("收起") : t("更多"),
            <Button
              icon={more ? <ChevronUp /> : <Ellipsis />}
              size="small"
              aria-expanded={more}
              onClick={() => expand(!more)}
            >
              {more ? t("收起") : t("更多 · {0}", overflow)}
            </Button>,
          )}
        </div>
      )}
      <div style={{order: 21}}>
        {iconAction(
          t("布局"),
          <Button icon={<SlidersHorizontal />} size="small" onClick={() => settings(true)}>
            {t("布局")}
          </Button>,
        )}
      </div>
      <Drawer title={t("对话布局与工具栏")} open={open} onClose={() => settings(false)}>
        <div className="chat-tools">
          <Button aria-pressed={prefs.minimal} onClick={() => save({...prefs, minimal: !prefs.minimal})}>
            {prefs.minimal ? t("退出极简模式") : t("极简模式")}
          </Button>
          {(["sessions", "canvas", "editor"] as const).map((k, i) => {
            const min = [170, 26, 0][i],
              max = [420, 65, 360][i],
              step = [20, 3, 40][i];
            return (
              <div className="layout-item" key={k}>
                <strong>{[t("会话栏宽度"), t("画布抽屉宽度"), t("输入框高度")][i]}</strong>
                <Button
                  size="small"
                  disabled={prefs[k] <= min}
                  onClick={() => save({...prefs, [k]: Math.max(min, prefs[k] - step)})}
                >
                  −
                </Button>
                <span>{prefs[k] ? prefs[k] + (i === 1 ? "%" : "px") : t("自动")}</span>
                <Button
                  size="small"
                  disabled={prefs[k] >= max}
                  onClick={() => save({...prefs, [k]: Math.min(max, prefs[k] + step)})}
                >
                  ＋
                </Button>
              </div>
            );
          })}
          <small>{t("排在前面的工具优先显示，空间不足时其余工具移到“更多”。")}</small>
          {prefs.order.map((id, i) => {
            const hidden = prefs.hidden.includes(id);
            function move(delta: number) {
              const list = [...prefs.order];
              list.splice(i, 1);
              list.splice(i + delta, 0, id);
              save({...prefs, order: list});
            }
            return (
              <div key={id} className="layout-item">
                <span>{t(names[id])}</span>
                <Button size="small" disabled={!i} onClick={() => move(-1)}>
                  {t("上移")}
                </Button>
                <Button size="small" disabled={i === names.length - 1} onClick={() => move(1)}>
                  {t("下移")}
                </Button>
                <Button
                  size="small"
                  aria-pressed={!hidden}
                  onClick={() =>
                    save({
                      ...prefs,
                      hidden: hidden ? prefs.hidden.filter((n) => n !== id) : [...prefs.hidden, id],
                    })
                  }
                >
                  {hidden ? t("显示") : t("隐藏")}
                </Button>
              </div>
            );
          })}
          <Button onClick={() => save(defaults)}>{t("恢复默认布局")}</Button>
        </div>
      </Drawer>
    </div>
  );
}
