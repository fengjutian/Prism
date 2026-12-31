import {useEffect, useState} from "react";
import {ChevronDown, ChevronUp} from "lucide-react";
import {Button} from "@prism/ui";
import {api, fetchArtifactBlob} from "../../../../api";
import type {Message} from "../../../../types";
import {usePreferences} from "../../../../preferences/Preferences";
import {openDocx} from "../document/docxEditing";

export function inspectWordSource(bytes: Uint8Array) {
  const doc = openDocx(bytes);
  const paragraphs = doc.displayRows.filter((r) => r.text.trim());
  const text = paragraphs.map((r) => r.text).join("\n");
  const body = paragraphs.filter((r) => !r.cell && r.text.trim().length >= 30);
  const sizes = new Map<number, number>();
  let measured = 0;
  for (const row of body) {
    const size = doc.styles[row.index]?.size;
    if (!size) continue;
    measured++;
    sizes.set(size, (sizes.get(size) ?? 0) + 1);
  }
  const seen = new Set<string>();
  let repeats = 0;
  for (const row of body) {
    const line = row.text.trim();
    if (seen.has(line)) repeats++;
    seen.add(line);
  }
  const missing = paragraphs.filter((r) => /\{\{[^{}]+\}\}|待补充|待填写|\bTODO\b/i.test(r.text)).length;
  const punctuation = paragraphs.filter((r) => /([，。；：])\1|[ \t]{3,}/.test(r.text)).length;
  return {
    characters: text.replace(/\s/g, "").length,
    excerpt: text.slice(0, 900),
    tables: doc.objects.tables.length,
    images: doc.objects.pictures.length,
    checks: [
      [missing, paragraphs.length],
      [repeats, body.length],
      [measured - Math.max(0, ...sizes.values()), measured],
      [punctuation, paragraphs.length],
    ],
  };
}

export function WordInsights({
  id,
  file,
  onExcerpt,
  pages,
  history,
}: {
  id?: string;
  file?: File;
  onExcerpt?: (value: string) => void;
  pages?: number;
  history?: string[];
}) {
  const {t} = usePreferences();
  const [info, setInfo] = useState<ReturnType<typeof inspectWordSource> | null>();
  const [messages, setMessages] = useState<Message[]>([]);
  const [failed, setFailed] = useState(false);
  const [refresh, setRefresh] = useState(0);
  useEffect(() => {
    let stale = false;
    setInfo(undefined);
    async function read() {
      const source = file ?? (id ? await fetchArtifactBlob(id) : undefined);
      if (!source || source.size > 16 * 1024 * 1024) throw new Error();
      const bytes = await source.arrayBuffer();
      if (stale) return;
      const analysis = inspectWordSource(new Uint8Array(bytes));
      setInfo(analysis);
      if (!file) onExcerpt?.(analysis.excerpt);
    }
    void read().catch(() => {
      if (!stale) setInfo(null);
    });
    return () => {
      stale = true;
    };
  }, [id, file, onExcerpt]);
  useEffect(() => {
    if (!history?.length) return;
    let stale = false;
    if (refresh > 0) setMessages([]);
    setFailed(false);
    void Promise.all(
      history.map(async (key) => {
        let result = await api.messages(key, 0, 20);
        if (result.total > 20) result = await api.messages(key, result.total - 20, 20);
        return result.items.filter(
          (m) =>
            m.conversation_id === key && (m.role === "user" || m.role === "assistant") && m.content.trim(),
        );
      }),
    )
      .then((results) => {
        if (!stale) setMessages(results.flat().slice(-10));
      })
      .catch(() => {
        if (!stale) setFailed(true);
      });
    return () => {
      stale = true;
    };
  }, [history, refresh]);
  const [scoresOpen, setScoresOpen] = useState(false);
  const labels = [
    t("内容 · 无占位符"),
    t("结构 · 长段未重复"),
    t("排版 · 长段字号一致"),
    t("规范 · 标点与空格"),
  ];
  return (
    <div className="ws-insights">
      <strong>{t("文档分析")}</strong>
      {info === undefined ? (
        <small>{t("加载中…")}</small>
      ) : !info ? (
        <small>{t("无法分析文档，文件不可读或超过 16 MB。")}</small>
      ) : (
        <>
          <div className="ws-counts">
            {[
              [t("页数"), pages ?? "—"],
              [t("字符数"), info.characters],
              [t("图片"), info.images],
              [t("表格"), info.tables],
            ].map(([label, value]) => (
              <div key={label}>
                <b>{value}</b>
                <small>{label}</small>
              </div>
            ))}
          </div>
          <Button
            type="text"
            className="ws-score-toggle"
            aria-expanded={scoresOpen}
            icon={scoresOpen ? <ChevronUp size={16} aria-hidden /> : <ChevronDown size={16} aria-hidden />}
            onClick={() => setScoresOpen((open) => !open)}
          >
            <strong>{t("质量评分")}</strong>
          </Button>
          {scoresOpen && (
            <>
              <small>{t("按段落通过率计分。长段指至少 30 字的正文，缺少样本时不评分。")}</small>
              {info.checks.map(([bad, total], i) => (
                <div key={labels[i]} className="ws-score">
                  <span>{labels[i]}</span>
                  <span>
                    {total
                      ? t("{0} 分 · {1}/{2}", Math.round(((total - bad) * 100) / total), total - bad, total)
                      : "—"}
                  </span>
                </div>
              ))}
            </>
          )}
        </>
      )}
      <div className="word-studio-row">
        <strong>{t("本次会话记录")}</strong>
        {history?.length ? (
          <Button size="small" type="text" onClick={() => setRefresh(refresh + 1)}>
            {t("刷新")}
          </Button>
        ) : null}
      </div>
      {failed ? (
        <small role="alert">{t("读取对话失败，请刷新。")}</small>
      ) : !messages.length ? (
        <small>{t("暂无此文档的对话记录")}</small>
      ) : (
        messages.map((m) => (
          <article key={m.id}>
            <b>{m.role === "assistant" ? t("Word 专家") : t("你")}</b>
            <p>{m.content}</p>
          </article>
        ))
      )}
    </div>
  );
}
