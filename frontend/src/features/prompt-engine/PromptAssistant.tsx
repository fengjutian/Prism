import {Button, Checkbox, Modal} from "@prism/ui";
import {ListChecks, Undo2} from "lucide-react";
import {useState} from "react";
import {usePreferences} from "../../preferences/Preferences";
import {analyzePrompt, enhancePrompt, type Dimension} from "./engine";

type Props = {
  source: string;
  title?: string;
  disabled?: boolean;
  compact?: boolean;
  hasAttachments?: boolean;
  onApply: (value: string) => void;
};

export function PromptAssistant({source, title, disabled, compact, hasAttachments, onApply}: Props) {
  const {t} = usePreferences();
  const [draft, setDraft] = useState<{original: string; selected: Dimension[]}>();
  const [undo, setUndo] = useState<{before: string; after: string}>();
  const context = {title, hasAttachments, translate: t};
  const open = () => {
    const {suggestions} = analyzePrompt(source, context);
    setDraft({original: source, selected: suggestions.map((item) => item.id)});
  };
  const result = draft && enhancePrompt(draft.original, context, draft.selected);
  const stale = draft?.original !== source;
  const canUndo = undo && source === undo.after;
  return (
    <>
      <Button
        size="small"
        type={compact ? "text" : "link"}
        disabled={disabled || !source.trim()}
        aria-label={t("补全提示词")}
        title={t("补全提示词")}
        icon={<ListChecks size={16} aria-hidden="true" />}
        onClick={open}
      >
        {compact ? null : t("补全提示词")}
      </Button>
      {canUndo && (
        <Button
          type="text"
          size="small"
          disabled={disabled}
          title={t("撤销补全")}
          aria-label={t("撤销补全")}
          onClick={() => {
            onApply(undo.before);
            setUndo(undefined);
          }}
        >
          <Undo2 size={16} aria-hidden="true" />
          {!compact && t("撤销补全")}
        </Button>
      )}
      {draft && result && (
        <Modal open title={t("提示词引擎")} footer={null} width={680} onCancel={() => setDraft(undefined)}>
          <div style={{display: "grid", gap: 14}}>
            <strong>
              {t("本地检查 · {0} · 已覆盖 {1}/{2} 项", result.domain, result.covered.length, 7)}
            </strong>
            {result.covered.length > 0 && (
              <div style={{display: "flex", gap: 8, flexWrap: "wrap"}}>
                {result.covered.map((item) => (
                  <span
                    key={item.id}
                    style={{
                      padding: "4px 8px",
                      borderRadius: 6,
                      background: "var(--subtle)",
                      color: "var(--accent)",
                    }}
                  >
                    {item.label}
                  </span>
                ))}
              </div>
            )}
            {stale ? (
              <p role="alert">{t("原文已变化，请重新检查。")}</p>
            ) : result.locked ? (
              <p>{t("检测到明确限制，已保留原文。")}</p>
            ) : !result.suggestions.length ? (
              <p>{t("已覆盖主要要求，无需补充。")}</p>
            ) : (
              <>
                <span>{t("选择要补充的要求，原文会保留。")}</span>
                <div style={{display: "grid", gap: 12, maxHeight: "40vh", overflow: "auto"}}>
                  {result.suggestions.map((item) => (
                    <Checkbox
                      key={item.id}
                      checked={draft.selected.includes(item.id)}
                      onChange={(event) => {
                        const selected = event.target.checked
                          ? [...draft.selected, item.id]
                          : draft.selected.filter((id) => id !== item.id);
                        setDraft({...draft, selected});
                      }}
                    >
                      <span style={{whiteSpace: "normal", lineHeight: 1.65}}>
                        <strong>{item.label}</strong>　{item.text}
                      </span>
                    </Checkbox>
                  ))}
                </div>
                <strong>{t("补全后的提示词")}</strong>
                <div
                  style={{
                    whiteSpace: "pre-wrap",
                    overflowWrap: "anywhere",
                    overflow: "auto",
                    maxHeight: "20vh",
                    padding: 12,
                    borderRadius: 8,
                    background: "var(--subtle)",
                  }}
                >
                  {result.prompt}
                </div>
              </>
            )}
            <div style={{display: "flex", justifyContent: "flex-end", gap: 8}}>
              <Button onClick={() => setDraft(undefined)}>{t("取消")}</Button>
              <Button
                type="primary"
                disabled={disabled || stale || !result.applied.length}
                onClick={() => {
                  if (stale || disabled || !result.applied.length) return;
                  setUndo({before: source, after: result.prompt});
                  onApply(result.prompt);
                  setDraft(undefined);
                }}
              >
                {t("应用所选")}
              </Button>
            </div>
          </div>
        </Modal>
      )}
    </>
  );
}
