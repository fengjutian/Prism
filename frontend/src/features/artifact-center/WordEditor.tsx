import {Button, Input, Textarea} from "@prism/ui";
import {useEffect, useState} from "react";
import {fetchArtifactBlob, saveResultBlob} from "../../api";
import {usePreferences} from "../../preferences/Preferences";
import {difference, openDocx} from "./docxEditing";

type Edits = Map<number, string>;
type Props = {
  source: string | File;
  name: string;
  busy: boolean;
  onChange: (file?: File) => void;
  onDirty: (dirty: boolean) => void;
};

export function WordEditor({source, name, busy, onChange, onDirty}: Props) {
  const {t} = usePreferences();
  const [doc, setDoc] = useState<ReturnType<typeof openDocx>>();
  const [failed, setFailed] = useState(false);
  const [error, setError] = useState(false);
  const [query, setQuery] = useState("");
  const [limit, setLimit] = useState(50);
  const [active, setActive] = useState(-1);
  const [draft, setDraft] = useState("");
  const [history, setHistory] = useState<Edits[]>([new Map()]);
  const [position, setPosition] = useState(0);
  const edits = history[position];
  const filename = t("{0}-修改稿.docx", name.replace(/\.docx$/i, ""));
  useEffect(() => {
    let stale = false;
    async function load() {
      const blob = typeof source === "string" ? await fetchArtifactBlob(source) : source;
      if (blob.size > 32 * 1024 * 1024) throw new Error();
      const data = await blob.arrayBuffer();
      if (stale) return;
      const opened = openDocx(new Uint8Array(data));
      setDoc(opened);
      const first = opened.rows.find((r) => r.editable);
      if (first) {
        setActive(first.index);
        setDraft(first.text);
      }
    }
    void load().catch(() => {
      if (!stale) setFailed(true);
    });
    return () => {
      stale = true;
    };
  }, [source]);
  const row = doc?.rows[active];
  const original = edits.get(active) ?? row?.text ?? "";
  const dirty = original !== draft;
  useEffect(() => {
    onDirty(dirty);
    return () => onDirty(false);
  }, [dirty, onDirty]);
  if (failed)
    return <p role="alert">{t("此文档无法安全编辑。请使用未加密、未保护且解压后不超过 32 MB 的 DOCX。")}</p>;
  if (!doc) return <p>{t("加载中…")}</p>;
  const rows = doc.rows.filter(
    (r) => !query || (edits.get(r.index) ?? r.text).toLowerCase().includes(query.toLowerCase()),
  );
  const diff = difference(original, draft);
  const invalid = /[\r\n\t]/.test(draft);
  function move(stack: Edits[], index: number) {
    if (!doc) return;
    try {
      const next = stack[index];
      onChange(next.size ? doc.save(next, filename) : undefined);
      setHistory(stack);
      setPosition(index);
      setDraft(next.get(active) ?? row?.text ?? "");
      setError(false);
    } catch {
      setError(true);
    }
  }
  function apply() {
    if (!row || invalid || !dirty) return;
    const next = new Map(edits);
    if (draft === row.text) next.delete(active);
    else next.set(active, draft);
    const stack = [...history.slice(0, position + 1), next].slice(-51);
    move(stack, stack.length - 1);
  }
  return (
    <section className="ws-local">
      <div className="ws-row">
        <strong>{t("已修改 {0} 段", edits.size)}</strong>
        <div className="ws-actions">
          <Button disabled={busy || dirty || !position} onClick={() => move(history, position - 1)}>
            {t("撤销")}
          </Button>
          <Button
            disabled={busy || dirty || position === history.length - 1}
            onClick={() => move(history, position + 1)}
          >
            {t("重做")}
          </Button>
          <Button
            disabled={busy || dirty}
            type="primary"
            onClick={async () => {
              try {
                await saveResultBlob(doc.save(edits, filename), filename);
                setError(false);
              } catch {
                setError(true);
              }
            }}
          >
            {t("另存副本")}
          </Button>
        </div>
      </div>
      <small>{t("修改仅保存在当前页面。离开前请另存副本。")}</small>
      {error && <p role="alert">{t("保存失败，请重试。")}</p>}
      <div className="ws-paragraphs">
        <aside>
          <Input
            aria-label={t("搜索正文")}
            placeholder={t("搜索正文")}
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              setLimit(50);
            }}
          />
          {rows.slice(0, limit).map((r) => (
            <Button
              key={r.index}
              type={active === r.index ? "default" : "text"}
              aria-pressed={active === r.index}
              disabled={!r.editable || dirty || busy}
              onClick={() => {
                setActive(r.index);
                setDraft(edits.get(r.index) ?? r.text);
              }}
            >
              <span>
                <small>
                  {t("段落 {0}", r.index + 1)} {!r.editable && t("含复杂格式，已锁定")}
                </small>
                <br />
                {(edits.get(r.index) ?? r.text).slice(0, 70) || t("空段落")}
              </span>
            </Button>
          ))}
          {!rows.length && t("未找到正文段落")}
          {rows.length > limit && <Button onClick={() => setLimit(limit + 50)}>{t("加载更多")}</Button>}
        </aside>
        {row && (
          <div className="ws-edit-body">
            <strong>{t("段落 {0}", active + 1)}</strong>
            <Textarea
              rows={7}
              value={draft}
              disabled={busy}
              aria-label={t("编辑文本")}
              maxLength={50000}
              onChange={(e) => setDraft(e.target.value)}
            />
            {invalid && <small role="alert">{t("仅支持单段文字，请去掉换行和制表符。")}</small>}
            {dirty && (
              <div className="ws-diff">
                <small>{t("原文")}</small>
                <p>
                  {diff.prefix}
                  <del>{diff.removed}</del>
                  {diff.suffix}
                </p>
                <small>{t("修改后")}</small>
                <p>
                  {diff.prefix}
                  <ins>{diff.added}</ins>
                  {diff.suffix}
                </p>
              </div>
            )}
            <div className="ws-actions">
              <Button disabled={busy || !dirty} onClick={() => setDraft(original)}>
                {t("放弃修改")}
              </Button>
              <Button type="primary" disabled={busy || !dirty || invalid} onClick={apply}>
                {t("应用到副本")}
              </Button>
            </div>
          </div>
        )}
      </div>
    </section>
  );
}
