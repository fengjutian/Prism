import {Button, PopoverPrimitive as Popover} from "@prism/ui";
import {
  Activity,
  BookOpen,
  Focus,
  GitFork,
  MessageSquarePlus,
  Sparkles,
  History,
  LayoutGrid,
  PackageOpen,
  PanelsTopLeft,
  X,
} from "lucide-react";
import {useState} from "react";
import {usePreferences} from "../../../preferences/Preferences";
import "./quickTools.css";

interface Props {
  createConversation: () => void;
  fork?: () => void;
  distill?: () => void;
  workbench: () => void;
  details?: () => void;
  history: () => void;
  canvas: boolean;
  toggleCanvas: () => void;
  reading: boolean;
  toggleReading: () => void;
  focused: boolean;
  toggleFocus: () => void;
}

export function QuickTools(props: Props) {
  const [open, setOpen] = useState(false);
  const {t} = usePreferences();
  const title = t("常用工具");
  const tools = [
    {label: t("成果工作台"), icon: PackageOpen, action: props.workbench},
    {label: t("执行详情"), icon: Activity, action: props.details},
    {label: t("会话历史"), icon: History, action: props.history},
    {label: t("画布"), icon: PanelsTopLeft, action: props.toggleCanvas, active: props.canvas},
    {label: t("阅读"), icon: BookOpen, action: props.toggleReading, active: props.reading},
    {label: t("专注"), icon: Focus, action: props.toggleFocus, active: props.focused},
    {label: t("新建会话"), icon: MessageSquarePlus, action: props.createConversation},
    {label: t("分叉会话"), icon: GitFork, action: props.fork},
    {label: t("提炼记忆"), icon: Sparkles, action: props.distill},
  ];
  return (
    <Popover.Root open={open} onOpenChange={setOpen}>
      <Popover.Trigger type="button" className="chat-quick-trigger" aria-label={title} title={title}>
        {open ? <X size={18} /> : <LayoutGrid size={18} />}
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Positioner
          side="top"
          align="end"
          sideOffset={8}
          collisionPadding={10}
          className="chat-quick-layer"
        >
          <Popover.Popup className="chat-quick-panel">
            <Popover.Title className="chat-quick-title">{title}</Popover.Title>
            <div className="chat-quick-grid">
              {tools.map(({label, icon: Icon, action, active}) => (
                <Button
                  key={label}
                  icon={<Icon size={19} aria-hidden="true" />}
                  type="text"
                  disabled={!action}
                  aria-pressed={active}
                  onClick={() => {
                    setOpen(false);
                    action?.();
                  }}
                >
                  {label}
                </Button>
              ))}
            </div>
          </Popover.Popup>
        </Popover.Positioner>
      </Popover.Portal>
    </Popover.Root>
  );
}
