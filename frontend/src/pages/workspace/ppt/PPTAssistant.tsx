import {Button, Spin} from "@prism/ui";
import {useState} from "react";
import {api} from "../../../api";
import {usePreferences} from "../../../preferences/Preferences";
import type {PPTSlide} from "./PPTDocument";
import {PPTCanvas} from "./PPTCanvas";

export function PPTAssistant({
  slide,
  index,
  agentId,
  apply,
}: {
  slide: PPTSlide;
  index: number;
  agentId?: string;
  apply: (slides: PPTSlide[]) => void;
}) {
  const {t} = usePreferences();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);
  const [suggestion, setSuggestion] = useState<{source: PPTSlide; pages: PPTSlide[]}>();
  const actions = [t("重写本页"), t("精简内容"), t("生成讲稿"), t("扩写为多页"), t("自动排版")];
  async function ask(action: number) {
    if (!agentId) return;
    setBusy(true);
    setError(false);
    setSuggestion(undefined);
    try {
      const chat = await api.createConversation(agentId, "ask");
      const prompt = t(
        "仅处理本页文字，不调用工具或生成文件。任务为{0}。保留事实，沿用原文语言。除扩写外只返回一页，扩写最多五页。仅返回 JSON 数组，每项包含字符串 title、body、notes 和 layout（cover、body、split、cards 或 end）。原文如下\n{1}",
        actions[action],
        JSON.stringify(slide),
      );
      const result = await api.sendMessage(chat.id, prompt);
      const data: unknown = JSON.parse(
        result.assistant_message.content.trim().replace(/^```(?:json)?\s*|\s*```$/gi, ""),
      );
      if (!Array.isArray(data) || !data.length || data.length > (action === 3 ? 5 : 1)) throw new Error();
      const pages = data.map((value): PPTSlide => {
        if (
          typeof value?.title !== "string" ||
          typeof value.body !== "string" ||
          !(value.title + value.body).trim()
        )
          throw new Error();
        const layout = ["cover", "body", "split", "cards", "end"].includes(value.layout)
          ? value.layout
          : slide.layout;
        if (action === 2) {
          if (typeof value.notes !== "string" || !value.notes.trim()) throw new Error();
          return {...slide, notes: value.notes};
        }
        if (action === 4) return {...slide, layout};
        return {
          ...slide,
          title: value.title,
          body: value.body,
          layout,
          notes: typeof value.notes === "string" ? value.notes : slide.notes,
        };
      });
      setSuggestion({source: slide, pages});
    } catch {
      setError(true);
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <small>
        {agentId ? t("点击操作会将当前页文字和备注发送给 PPT 专家，并新建对话。") : t("请先创建 PPT 专家。")}
      </small>
      <div className="ws-actions">
        {actions.map((label, i) => (
          <Button
            key={label}
            disabled={busy || !agentId || !(slide.title + slide.body).trim()}
            onClick={() => ask(i)}
          >
            {label}
          </Button>
        ))}
      </div>
      {busy && <Spin />}
      {error && <small role="alert">{t("未获得可用的修改建议，请重试。")}</small>}
      {suggestion && suggestion.source === slide && (
        <>
          {suggestion.pages.map((item, i) => (
            // biome-ignore lint/suspicious/noArrayIndexKey: Read-only suggestions are ordered.
            <div key={i} className="ppt-suggestion">
              <PPTCanvas slide={item} index={index + i} />
              <p>{item.notes}</p>
            </div>
          ))}
          <div className="ws-actions">
            <Button
              type="primary"
              onClick={() => {
                apply(suggestion.pages);
                setSuggestion(undefined);
              }}
            >
              {t("接受修改")}
            </Button>
            <Button onClick={() => setSuggestion(undefined)}>{t("拒绝修改")}</Button>
          </div>
        </>
      )}
    </>
  );
}
