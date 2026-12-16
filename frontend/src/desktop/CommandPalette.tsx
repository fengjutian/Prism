import {CommandMenu, type MenuCommand} from "@prism/ui";
import {Bot, Settings2} from "lucide-react";
import {useMemo} from "react";
import {useNavigate} from "react-router-dom";
import {usePreferences} from "../preferences/Preferences";
import {navigation, settingsItem, viewPath} from "../routes/navigation";
import {useAuth} from "../stores/auth";
import {useWorkspace} from "../stores/workspace";
import {useDesktopUi} from "./ui";
import "./desktop.css";

export function CommandPalette() {
  const {t} = usePreferences();
  const navigate = useNavigate();
  const token = useAuth((state) => state.token);
  const permissions = useAuth((state) => state.me?.permissions);
  const open = useDesktopUi((state) => state.commandOpen);
  const setOpen = useDesktopUi((state) => state.setCommandOpen);
  const agents = useWorkspace((state) => state.agents);
  const setActive = useWorkspace((state) => state.setActive);
  const commands = useMemo<MenuCommand[]>(() => {
    const pages = navigation.flatMap((group) =>
      group.items
        .filter((item) => !item.permission || permissions?.includes(item.permission))
        .map((item) => ({
          key: item.id,
          label: t(item.label),
          description: t(group.label),
          icon: item.icon,
          keywords: [group.label],
          onSelect: () => navigate(viewPath(item.id)),
        })),
    );
    const settings: MenuCommand = {
      key: settingsItem.id,
      label: t(settingsItem.label),
      description: t("应用"),
      icon: <Settings2 size={17} />,
      onSelect: () => navigate(viewPath(settingsItem.id)),
    };
    const agentCommands = agents.map((agent) => ({
      key: `agent-${agent.id}`,
      label: agent.name,
      description: agent.model,
      icon: <Bot size={17} />,
      keywords: ["Agent", agent.model],
      onSelect: () => {
        setActive(agent.id);
        navigate("/chat");
      },
    }));
    return [...pages, settings, ...agentCommands];
  }, [agents, navigate, permissions, setActive, t]);
  if (!token) return null;
  return (
    <CommandMenu
      open={open}
      onOpenChange={setOpen}
      commands={commands}
      title={t("搜索或跳转")}
      placeholder={t("搜索页面、Agent 或操作…")}
      emptyText={t("没有匹配的结果")}
    />
  );
}
