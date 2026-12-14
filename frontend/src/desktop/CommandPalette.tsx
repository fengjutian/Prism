import {Input as ShadInput, Button as ShadButton} from "@ui/shadcn";
import {useEffect, useMemo, useRef, useState} from "react";
import type {ReactNode} from "react";
import {useNavigate} from "react-router-dom";
import {Dialog as BaseDialog} from "@base-ui/react/dialog";
import {ArrowDown, ArrowUp, Bot, CornerDownLeft, Search, Settings2} from "lucide-react";
import {navigation, settingsItem, viewPath} from "../routes/navigation";
import {usePreferences} from "../preferences/Preferences";
import {useAuth} from "../stores/auth";
import {useWorkspace} from "../stores/workspace";
import {useDesktopUi} from "./ui";
import "./desktop.css";

interface PaletteEntry {
  id: string;
  label: string;
  group: string;
  icon: ReactNode;
  hint?: string;
  run: () => void;
}

export function CommandPalette() {
  const {t} = usePreferences();
  const navigate = useNavigate();
  const token = useAuth((state) => state.token);
  const permissions = useAuth((state) => state.me?.permissions);
  const open = useDesktopUi((state) => state.commandOpen);
  const setOpen = useDesktopUi((state) => state.setCommandOpen);
  const agents = useWorkspace((state) => state.agents);
  const setActive = useWorkspace((state) => state.setActive);
  const [query, setQuery] = useState("");
  const [selected, setSelected] = useState(0);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const listRef = useRef<HTMLDivElement | null>(null);

  const entries = useMemo<PaletteEntry[]>(() => {
    const navEntries = navigation.flatMap((group) =>
      group.items
        .filter((item) => !item.permission || permissions?.includes(item.permission))
        .map((item) => ({
          id: item.id,
          label: t(item.label),
          group: t(group.label),
          icon: item.icon,
          run: () => navigate(viewPath(item.id)),
        })),
    );
    const settingsEntry: PaletteEntry = {
      id: settingsItem.id,
      label: t(settingsItem.label),
      group: t("应用"),
      icon: <Settings2 size={17} />,
      run: () => navigate(viewPath(settingsItem.id)),
    };
    const agentEntries = agents.map((agent) => ({
      id: `agent-${agent.id}`,
      label: agent.name,
      group: t("Agent"),
      hint: agent.model,
      icon: <Bot size={17} />,
      run: () => {
        setActive(agent.id);
        navigate("/chat");
      },
    }));
    return [...navEntries, settingsEntry, ...agentEntries];
  }, [agents, navigate, permissions, setActive, t]);

  const filtered = useMemo(() => {
    const needle = query.trim().toLowerCase();
    if (!needle) return entries;
    return entries.filter((entry) =>
      `${entry.label} ${entry.group} ${entry.hint ?? ""}`.toLowerCase().includes(needle),
    );
  }, [entries, query]);

  useEffect(() => {
    if (!open) return;
    setQuery("");
    setSelected(0);
    const timer = window.setTimeout(() => inputRef.current?.focus(), 30);
    return () => window.clearTimeout(timer);
  }, [open]);

  // biome-ignore lint/correctness/useExhaustiveDependencies: query 是让选中项归零的信号，效果体内不需要读取
  useEffect(() => {
    setSelected(0);
  }, [query]);

  useEffect(() => {
    listRef.current
      ?.querySelector<HTMLElement>(`[data-index="${selected}"]`)
      ?.scrollIntoView({block: "nearest"});
  }, [selected]);

  if (!token) return null;

  function choose(entry: PaletteEntry | undefined) {
    if (!entry) return;
    entry.run();
    setOpen(false);
  }

  return (
    <BaseDialog.Root open={open} onOpenChange={setOpen}>
      <BaseDialog.Portal>
        <BaseDialog.Backdrop className="command-backdrop" />
        <BaseDialog.Popup className="command-dialog">
          <BaseDialog.Title className="sr-only">{t("搜索或跳转")}</BaseDialog.Title>
          <div className="command-search">
            <Search size={19} aria-hidden="true" />
            <ShadInput
              ref={inputRef}
              value={query}
              placeholder={t("搜索页面、Agent 或操作…")}
              aria-label={t("搜索或跳转")}
              onChange={(event) => setQuery(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "ArrowDown") {
                  event.preventDefault();
                  setSelected((current) => (filtered.length ? (current + 1) % filtered.length : 0));
                } else if (event.key === "ArrowUp") {
                  event.preventDefault();
                  setSelected((current) =>
                    filtered.length ? (current - 1 + filtered.length) % filtered.length : 0,
                  );
                } else if (event.key === "Enter") {
                  event.preventDefault();
                  choose(filtered[selected]);
                }
              }}
            />
            <kbd>Esc</kbd>
          </div>
          <div className="command-results" ref={listRef} role="listbox" aria-label={t("搜索结果")}>
            {filtered.length === 0 && <div className="command-empty">{t("没有匹配的结果")}</div>}
            {filtered.map((entry, index) => {
              const previous = filtered[index - 1];
              const showGroup = !previous || previous.group !== entry.group;
              return (
                <div key={entry.id}>
                  {showGroup && <div className="command-group">{entry.group}</div>}
                  <ShadButton
                    type="button"
                    role="option"
                    aria-selected={index === selected}
                    data-index={index}
                    className={`command-item ${index === selected ? "is-selected" : ""}`}
                    onMouseEnter={() => setSelected(index)}
                    onClick={() => choose(entry)}
                  >
                    <span className="command-item-icon">{entry.icon}</span>
                    <span className="command-item-label">{entry.label}</span>
                    {entry.hint && <span className="command-item-hint">{entry.hint}</span>}
                    {index === selected && (
                      <CornerDownLeft size={14} className="command-enter" aria-hidden="true" />
                    )}
                  </ShadButton>
                </div>
              );
            })}
          </div>
          <footer className="command-footer">
            <span>
              <ArrowUp size={12} />
              <ArrowDown size={12} />
              {t("选择")}
            </span>
            <span>
              <CornerDownLeft size={12} />
              {t("打开")}
            </span>
            <span className="command-footer-spacer" />
            <span>{t("快速跳转")}</span>
          </footer>
        </BaseDialog.Popup>
      </BaseDialog.Portal>
    </BaseDialog.Root>
  );
}
