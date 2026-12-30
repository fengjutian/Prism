import {Tooltip, FilePicker} from "@prism/ui";
import {clarify} from "../conversation/conversationHelpers";
import {Button, Checkbox, UnstyledButton} from "@prism/ui";
import {useEffect, useId, useRef, useState} from "react";
import {useNavigate} from "react-router-dom";
import type {KeyboardEvent, ReactNode} from "react";
import {ChatMessageInput as MessageInput} from "@prism/ui";
import "@chatscope/chat-ui-kit-styles/dist/default/styles.min.css";
import {ArrowUp, Database, Filter, FolderOpen, Square, SquareTerminal, Terminal, X} from "lucide-react";
import {Input, PopoverPrimitive as Popover, Select} from "@prism/ui";
import {usePreferences} from "../../../preferences/Preferences";
import {useUi} from "../../../stores/ui";
import {api} from "../../../api";
import {matchSlashCommand, planSlashCommand, suggestSlashCommands} from "../slash/slashCommands";
import {ComposerAttachments} from "./ComposerAttachments";
import {ChatReferences} from "../conversation/ChatReferences";
import {VoiceInput} from "./VoiceInput";
import {PromptAssistant} from "../../prompt-engine/PromptAssistant";
import "./composer.css";
import type {Artifact, KnowledgeBase, KnowledgeDocumentMetadata} from "../../../types";

interface Props {
  input: string;
  busy: boolean;
  onStop?: () => Promise<void>;
  stopping?: boolean;
  mode: "ask" | "plan" | "craft";
  changeMode: (mode: "ask" | "plan" | "craft") => void;
  supportsImages: boolean;
  setInput: (value: string) => void;
  send: (files?: readonly File[]) => Promise<boolean>;
  addConversation: () => Promise<void>;
  artifacts?: readonly Artifact[];
  removeArtifact?: (id: string) => void;
  /** 会话级模型覆盖；空串表示跟随 Agent。不传时不显示模型入口（新建会话的空态）。 */
  model?: string;
  agentModel?: string;
  changeModel?: (model: string) => void;
  knowledgeBaseIds?: string[];
  changeKnowledgeBases?: (ids: string[]) => void;
  knowledgeFilters?: KnowledgeDocumentMetadata;
  changeKnowledgeFilters?: (filters: KnowledgeDocumentMetadata) => void | Promise<void>;
  /** 输入框工具带里的额外入口（当前是「润色草稿」）；是否出现由调用方决定。 */
  assist?: ReactNode;
  runBar?: ReactNode;
  workDirectory?: string;
  choosingWorkDirectory?: boolean;
  onChooseWorkDirectory?: () => void;
  onRemoveWorkDirectory?: () => void;
}

/** 一个会话最多挂几个知识库——与服务端的校验保持一致。 */
const MAX_KNOWLEDGE_BASES = 5;

export function ChatComposer({
  input,
  busy,
  onStop,
  stopping,
  mode,
  changeMode,
  supportsImages,
  setInput,
  send,
  addConversation,
  artifacts = [],
  removeArtifact,
  model = "",
  agentModel = "",
  changeModel,
  knowledgeBaseIds = [],
  changeKnowledgeBases,
  knowledgeFilters,
  changeKnowledgeFilters,
  assist,
  runBar,
  workDirectory,
  choosingWorkDirectory,
  onChooseWorkDirectory,
  onRemoveWorkDirectory,
}: Props) {
  const {t} = usePreferences();
  const navigate = useNavigate();
  const menuId = useId();
  const inputArea = useRef<HTMLDivElement>(null);
  const latestInput = useRef(input);
  const [menuOpen, setMenuOpen] = useState(false);
  const [selection, setSelection] = useState<number | null>(null);
  const [filterDraft, setFilterDraft] = useState<KnowledgeDocumentMetadata>({});
  const activeFilters = Boolean(knowledgeFilters?.category || knowledgeFilters?.source);
  const filterChanged =
    (filterDraft.category?.trim() ?? "") !== (knowledgeFilters?.category ?? "") ||
    (filterDraft.source?.trim() ?? "") !== (knowledgeFilters?.source ?? "");
  const selectedCommand = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (selection !== null) selectedCommand.current?.scrollIntoView?.({block: "nearest"});
  }, [selection]);
  useEffect(() => {
    latestInput.current = input;
  }, [input]);
  const [help, setHelp] = useState(false);
  const [creating, setCreating] = useState(false);
  const [files, setFiles] = useState<File[]>([]);
  const addFilesRef = useRef<((next: File[]) => void) | null>(null);
  const setNotice = useUi((state) => state.setNotice);
  const setError = useUi((state) => state.setError);
  const [models, setModels] = useState<string[]>([]);
  const [bases, setBases] = useState<KnowledgeBase[]>([]);
  const [basesLoading, setBasesLoading] = useState(false);
  const disabled = busy || creating;
  const hasAttachments = files.length > 0 || artifacts.length > 0;
  const mention = input.match(/(?:^|\s)@([^\s@]*)$/u);
  const hint = clarify(input);
  const suggestions = menuOpen && !disabled && !hasAttachments ? suggestSlashCommands(input) : [];
  const selectedBases = knowledgeBaseIds.filter((id) => bases.some((base) => base.id === id));
  const baseName = (id: string) => bases.find((base) => base.id === id)?.name ?? id;
  // 勾选要基于「最新一次提交的值」而不是上一次渲染的 props：连续点两个库时，
  // 第一个 PATCH 还没回来，用 props 计算会把前一次的选择丢掉。
  const latestBases = useRef<string[]>(knowledgeBaseIds);
  useEffect(() => {
    latestBases.current = knowledgeBaseIds;
  }, [knowledgeBaseIds]);

  // 模型目录只在有模型入口时拉；它来自「模型供应商」里启用的模型。
  useEffect(() => {
    if (!changeModel) return;
    let stale = false;
    api
      .enabledModels()
      .then((result) => {
        if (!stale) setModels(result.models);
      })
      .catch(() => undefined);
    return () => {
      stale = true;
    };
  }, [changeModel]);

  // 知识库列表在打开输入框时拉一次：新建的库切回会话就能看到。
  useEffect(() => {
    if (!changeKnowledgeBases) return;
    let stale = false;
    setBasesLoading(true);
    api
      .knowledgeBases()
      .then((page) => {
        if (!stale) setBases(page.items);
      })
      .catch(() => undefined)
      .finally(() => {
        if (!stale) setBasesLoading(false);
      });
    return () => {
      stale = true;
    };
  }, [changeKnowledgeBases]);

  function toggleBase(id: string, checked: boolean) {
    if (!changeKnowledgeBases) return;
    const current = latestBases.current;
    const next = checked
      ? [...current, id]
          .filter((value, index, list) => list.indexOf(value) === index)
          .slice(0, MAX_KNOWLEDGE_BASES)
      : current.filter((value) => value !== id);
    latestBases.current = next;
    changeKnowledgeBases(next);
  }

  async function submit(value = input) {
    if (disabled || (!value.trim() && !hasAttachments)) return;
    const command = hasAttachments ? undefined : matchSlashCommand(value);
    setMenuOpen(false);
    setSelection(null);
    // 服务端命令交给 send() 执行并渲染结果卡片；这里只处理纯前端命令。
    if (command?.action !== "client") {
      setHelp(false);
      if (await send(files)) setFiles([]);
      return;
    }
    setInput("");
    inputArea.current?.querySelector<HTMLElement>("[contenteditable]")?.focus();
    // 客户端命令的去处在 planSlashCommand 里算好：这里只负责执行。
    const plan = planSlashCommand(value);
    if (!plan) return;
    switch (plan.kind) {
      case "help":
        setHelp(true);
        break;
      case "new":
        setCreating(true);
        try {
          await addConversation();
        } finally {
          setCreating(false);
        }
        break;
      case "mode":
        changeMode(plan.mode);
        break;
      case "navigate":
        navigate(plan.path);
        break;
      case "invalid":
        useUi.getState().setError(t(plan.message));
        break;
    }
  }

  function handleKey(event: KeyboardEvent<HTMLDivElement>) {
    if (event.nativeEvent.isComposing) return;
    if (event.key === "Escape") {
      setMenuOpen(false);
      setSelection(null);
      setHelp(false);
    } else if (suggestions.length && (event.key === "ArrowDown" || event.key === "ArrowUp")) {
      event.preventDefault();
      const step = event.key === "ArrowDown" ? 1 : -1;
      setSelection((current) =>
        current === null
          ? step === 1
            ? 0
            : suggestions.length - 1
          : (current + step + suggestions.length) % suggestions.length,
      );
    } else if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      void submit((selection !== null && suggestions[selection]?.name) || input);
    }
  }

  return (
    <div
      className="composer"
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget)) {
          setMenuOpen(false);
          setSelection(null);
        }
      }}
    >
      {runBar}
      {!disabled && !help && mention && (
        <div className="smart-task">
          <FilePicker multiple disabled={files.length >= 3} onFiles={(next) => addFilesRef.current?.(next)}>
            {t("@ 选择文件")}
          </FilePicker>
          <ChatReferences
            key={mention[1]}
            input={input}
            blocked={hasAttachments}
            bases={
              changeKnowledgeBases && selectedBases.length < MAX_KNOWLEDGE_BASES
                ? bases.filter((b) => !selectedBases.includes(b.id))
                : []
            }
            attach={(id) => toggleBase(id, true)}
          />
          {files
            .filter((f) => f.name.toLowerCase().includes(mention[1].toLowerCase()))
            .map((f, i) => (
              <Button
                key={i}
                size="small"
                onClick={() =>
                  setInput(input.slice(0, input.lastIndexOf("@")) + "@" + JSON.stringify(f.name) + " ")
                }
              >
                {f.name}
              </Button>
            ))}
          {workDirectory && mention[1] && (
            <Button
              size="small"
              onClick={() =>
                setInput(
                  input.slice(0, input.lastIndexOf("@")) +
                    t("请在授权工作目录内读取文件 {0}", JSON.stringify(mention[1])) +
                    " ",
                )
              }
            >
              {t("引用工作目录路径")}
            </Button>
          )}
        </div>
      )}
      {!disabled && !help && !mention && hint && (
        <div className="smart-task">
          <small>{hint.question}</small>
          {hint.choices.map((choice) => (
            <Button size="small" key={choice} onClick={() => setInput(input.trimEnd() + "\n" + choice)}>
              {choice}
            </Button>
          ))}
        </div>
      )}
      {(help || suggestions.length > 0) && (
        <section className="slash-menu" id={menuId} aria-label={t("斜杠命令")}>
          <ul>
            {(suggestions.length ? suggestions : suggestSlashCommands("/")).map((command, index) => (
              <li key={command.name}>
                <Button
                  type="button"
                  className={suggestions.length && selection === index ? "selected" : undefined}
                  ref={suggestions.length && selection === index ? selectedCommand : undefined}
                  disabled={disabled}
                  onClick={() => void submit(command.name)}
                >
                  <code>{command.name}</code>
                  <span>{t(command.description)}</span>
                </Button>
              </li>
            ))}
          </ul>
        </section>
      )}
      {selectedBases.length > 0 && (
        <ul className="composer-kb-chips" aria-label={t("已挂载的知识库")}>
          {selectedBases.map((id) => (
            <li key={id}>
              <Database size={13} aria-hidden="true" />
              <span>{baseName(id)}</span>
              <UnstyledButton
                type="button"
                disabled={disabled}
                aria-label={t("移除知识库 {0}", baseName(id))}
                title={t("移除知识库 {0}", baseName(id))}
                onClick={() => toggleBase(id, false)}
              >
                <X size={12} aria-hidden="true" />
              </UnstyledButton>
            </li>
          ))}
        </ul>
      )}
      {workDirectory && (
        <div className="composer-workdir-path" title={workDirectory}>
          <FolderOpen size={14} aria-hidden="true" />
          <span className="composer-workdir-path-text">{workDirectory}</span>
          {onRemoveWorkDirectory && (
            <UnstyledButton
              type="button"
              className="composer-workdir-remove"
              disabled={choosingWorkDirectory}
              aria-label={t("移除工作目录")}
              title={t("移除工作目录")}
              onClick={onRemoveWorkDirectory}
            >
              <X size={13} aria-hidden="true" />
            </UnstyledButton>
          )}
        </div>
      )}
      <div
        ref={inputArea}
        onFocus={() => setMenuOpen(true)}
        onKeyDownCapture={handleKey}
        onPasteCapture={(event) => {
          const clipboard = event.clipboardData;
          if (clipboard.files.length) {
            event.preventDefault();
            event.stopPropagation();
            addFilesRef.current?.(Array.from(clipboard.files));
          } else if (/<img\b/i.test(clipboard.getData("text/html"))) {
            // 富文本中的图片不能直接插入编辑器，保留选区和纯文本。
            event.preventDefault();
            event.stopPropagation();
            const text = clipboard.getData("text/plain");
            if (text) document.execCommand("insertText", false, text);
          }
        }}
        role="group"
        aria-label={t("消息")}
        aria-controls={help || suggestions.length ? menuId : undefined}
      >
        <MessageInput
          value={input
            .replaceAll("&", "&amp;")
            .replaceAll("<", "&lt;")
            .replaceAll(">", "&gt;")
            .replaceAll("\n", "<br>")}
          placeholder={t("描述你希望 Agent 完成的任务…")}
          sendOnReturnDisabled
          attachButton={false}
          sendButton={false}
          onChange={(_html, _text, plainText) => {
            setInput(plainText);
            setMenuOpen(true);
            setSelection(null);
            setHelp(false);
          }}
        />
      </div>
      {artifacts.length > 0 && (
        <ul aria-label={t("产物")}>
          {artifacts.map((item) => (
            <li key={item.id}>
              {item.path}{" "}
              <Button
                type="button"
                disabled={disabled}
                aria-label={t("移除附件 {0}", item.path)}
                onClick={() => removeArtifact?.(item.id)}
              >
                {t("移除")}
              </Button>
            </li>
          ))}
        </ul>
      )}
      <div className="composer-footer">
        <div className="composer-left">
          {onChooseWorkDirectory && (
            <Button
              type="button"
              className="composer-workdir-button"
              icon={<FolderOpen size={16} aria-hidden="true" />}
              disabled={disabled || choosingWorkDirectory}
              aria-label={t("选择工作目录")}
              title={workDirectory ? t("工作目录：{0}", workDirectory) : t("选择工作目录")}
              onClick={onChooseWorkDirectory}
            >
              {t("工作目录")}
            </Button>
          )}
          <ComposerAttachments
            addFilesRef={addFilesRef}
            files={files}
            disabled={disabled}
            supportsImages={supportsImages}
            onChange={(next) => {
              if (mention && next.length > files.length)
                setInput(
                  input.slice(0, input.lastIndexOf("@")) +
                    next
                      .slice(files.length)
                      .map((f) => "@" + JSON.stringify(f.name))
                      .join(" ") +
                    " ",
                );
              setFiles(next);
              setHelp(false);
              setSelection(null);
            }}
            onError={setNotice}
          />
          <VoiceInput
            disabled={disabled}
            onText={(text) =>
              setInput(`${latestInput.current}${latestInput.current.trim() ? " " : ""}${text}`)
            }
            onError={setError}
          />
          {changeKnowledgeBases && (
            <Popover.Root
              onOpenChange={(open) => {
                if (open) setFilterDraft(knowledgeFilters ?? {});
              }}
            >
              <Popover.Trigger
                className="composer-attachment-button composer-kb-trigger"
                aria-label={t("知识库")}
              >
                <Database size={16} aria-hidden="true" />
                {t("知识库")}
                {selectedBases.length > 0 && (
                  <span className="composer-kb-count">{selectedBases.length}</span>
                )}
                {activeFilters && (
                  <Tooltip title={t("已启用文档筛选")}>
                    <span className="composer-kb-filter-active">
                      <Filter size={13} aria-hidden="true" />
                    </span>
                  </Tooltip>
                )}
              </Popover.Trigger>
              <Popover.Portal>
                <Popover.Positioner
                  side="top"
                  align="start"
                  sideOffset={8}
                  className="composer-kb-positioner"
                >
                  <Popover.Popup className="composer-kb-popup" aria-label={t("会话知识库")}>
                    <p className="composer-kb-title">{t("本会话使用的知识库")}</p>
                    <p className="composer-kb-hint">{t("每轮会检索这些库，并把命中片段放进上下文。")}</p>
                    {basesLoading ? (
                      <p className="composer-kb-empty">{t("加载中…")}</p>
                    ) : bases.length === 0 ? (
                      <p className="composer-kb-empty">{t("还没有知识库，去侧栏「知识库」新建。")}</p>
                    ) : (
                      <ul className="composer-kb-list">
                        {bases.map((base) => {
                          const checked = selectedBases.includes(base.id);
                          return (
                            <li key={base.id}>
                              <Checkbox
                                className={checked ? "composer-kb-item is-checked" : "composer-kb-item"}
                                checked={checked}
                                disabled={
                                  disabled || (!checked && selectedBases.length >= MAX_KNOWLEDGE_BASES)
                                }
                                onChange={(event) => toggleBase(base.id, event.target.checked)}
                              >
                                <span className="composer-kb-name">{base.name}</span>
                                <small>{t("{0} 个片段", base.chunk_count)}</small>
                              </Checkbox>
                            </li>
                          );
                        })}
                      </ul>
                    )}
                    {selectedBases.length > 0 && (
                      <Button
                        type="button"
                        className="composer-kb-clear"
                        disabled={disabled}
                        onClick={() => changeKnowledgeBases([])}
                      >
                        {t("清空")}
                      </Button>
                    )}
                    {changeKnowledgeFilters && (
                      <fieldset className="composer-kb-filters" disabled={disabled}>
                        <legend>
                          <Filter size={14} aria-hidden="true" />
                          {t("文档筛选")}
                        </legend>
                        <label>
                          {t("分类")}
                          <Input
                            value={filterDraft.category ?? ""}
                            maxLength={120}
                            onChange={(event) =>
                              setFilterDraft({...filterDraft, category: event.target.value})
                            }
                          />
                        </label>
                        <label>
                          {t("来源")}
                          <Input
                            value={filterDraft.source ?? ""}
                            maxLength={500}
                            onChange={(event) => setFilterDraft({...filterDraft, source: event.target.value})}
                          />
                        </label>
                        <div className="composer-kb-filter-actions">
                          <Button
                            type="button"
                            disabled={disabled || !activeFilters}
                            onClick={() => {
                              setFilterDraft({});
                              void changeKnowledgeFilters({});
                            }}
                          >
                            {t("清除筛选")}
                          </Button>
                          <Button
                            type="button"
                            disabled={disabled || !filterChanged}
                            onClick={() =>
                              void changeKnowledgeFilters({
                                category: filterDraft.category?.trim() ?? "",
                                source: filterDraft.source?.trim() ?? "",
                              })
                            }
                          >
                            {t("应用筛选")}
                          </Button>
                        </div>
                      </fieldset>
                    )}
                  </Popover.Popup>
                </Popover.Positioner>
              </Popover.Portal>
            </Popover.Root>
          )}
          {input.trim() && !input.trimStart().startsWith("/") && (
            <PromptAssistant
              compact
              source={input}
              hasAttachments={hasAttachments}
              disabled={disabled}
              onApply={setInput}
            />
          )}
          {assist}
        </div>
        <div className="composer-actions">
          <div className="composer-tools">
            {changeModel && (
              <span className="composer-model">
                <Select
                  label={t("模型")}
                  value={model}
                  disabled={disabled}
                  popupClassName="composer-model-popup"
                  options={[
                    {value: "", label: agentModel ? `${t("跟随 Agent")} · ${agentModel}` : t("跟随 Agent")},
                    ...[...new Set([...models, ...(model ? [model] : [])])].map((item) => ({
                      value: item,
                      label: item,
                    })),
                  ]}
                  onChange={(value) => changeModel(value)}
                />
              </span>
            )}
            <Select
              label={t("运行模式")}
              value={mode}
              disabled={disabled}
              popupClassName="composer-mode-popup"
              options={[
                {value: "ask", label: t("ask")},
                {value: "plan", label: t("plan")},
                {value: "craft", label: t("craft")},
              ]}
              onChange={(value) => {
                if (value === "ask" || value === "plan" || value === "craft") changeMode(value);
              }}
            />
            <Button
              type="button"
              className="composer-attachment-button composer-slash-button"
              disabled={disabled || files.length > 0}
              aria-label={t("斜杠命令")}
              title={t("斜杠命令")}
              aria-expanded={help || suggestions.length > 0}
              aria-controls={help || suggestions.length > 0 ? menuId : undefined}
              onClick={() => {
                setHelp(!help);
                setMenuOpen(false);
                setSelection(null);
              }}
            >
              <Terminal size={16} aria-hidden="true" />
            </Button>
          </div>
          <div className="composer-send-group">
            {/* 终端入口：和「发送」挨在一起，因为它是同一类动作——把当前工作区交出去执行。
                走 /terminal 路由而不是在当前页开浮层，终端有自己的会话状态与倒计时。 */}
            <Button
              type="button"
              className="composer-terminal"
              title={t("打开终端")}
              aria-label={t("终端")}
              onClick={() => navigate("/terminal")}
            >
              <SquareTerminal size={17} strokeWidth={2} aria-hidden="true" />
            </Button>
            <Button
              type="button"
              className="primary composer-send"
              title={onStop ? t("停止任务") : t("Enter 发送 · Shift + Enter 换行")}
              aria-label={
                onStop
                  ? t(stopping ? "正在停止…" : "停止任务")
                  : busy
                    ? t("处理中…")
                    : creating
                      ? t("正在创建会话…")
                      : t("发送 ↑")
              }
              disabled={onStop ? stopping : disabled || (!input.trim() && !hasAttachments)}
              onClick={() => void (onStop ? onStop() : submit())}
            >
              {onStop ? (
                <Square size={16} aria-hidden="true" />
              ) : (
                <ArrowUp size={18} strokeWidth={2} aria-hidden="true" />
              )}
            </Button>
          </div>
        </div>
      </div>
    </div>
  );
}
