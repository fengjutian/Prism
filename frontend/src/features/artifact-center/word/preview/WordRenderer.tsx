import {Button, Select} from "@prism/ui";
import {useEffect, useState} from "react";
import {saveResultBlob} from "../../../../api";
import {usePreferences} from "../../../../preferences/Preferences";
import {WordPreview} from "./WordPreview";
import {browserPdf} from "../rendering/browserPdf";
import {
  browserPaper,
  detectEngines,
  resolveRender,
  type Engine,
  type NativeEngine,
} from "../rendering/wordRendering";

function useLabels(): Record<Engine, string> {
  const {t} = usePreferences();
  return {
    auto: t("自动选择渲染引擎"),
    word: "Microsoft Word",
    wps: "WPS Office",
    libre: t("本机 LibreOffice"),
    server: t("Prism 服务端 LibreOffice"),
    browser: t("浏览器本地预览"),
  };
}

export function EnginePicker({engine, change}: {engine: Engine; change: (value: Engine) => void}) {
  const {t} = usePreferences();
  const labels = useLabels();
  const [available, setAvailable] = useState<NativeEngine[]>([]);
  const [checking, setChecking] = useState(true);
  useEffect(() => {
    if (!checking) return;
    let active = true;
    void detectEngines().then((list) => {
      if (active) {
        setAvailable(list);
        setChecking(false);
      }
    });
    return () => {
      active = false;
    };
  }, [checking]);
  const choices: Engine[] = ["auto", ...available, "server", "browser"];
  if (!choices.includes(engine)) choices.push(engine);
  return (
    <>
      <Select
        aria-label={t("Word 渲染引擎")}
        value={engine}
        options={choices.map((value) => ({value, label: labels[value]}))}
        onChange={change}
      />
      <Button disabled={checking} onClick={() => setChecking(true)}>
        {t("重新检测引擎")}
      </Button>
      <small>
        {engine === "auto"
          ? t("优先本机 Word、WPS、LibreOffice。不可用时会将副本发送至 Prism 服务，最后尝试浏览器预览。")
          : engine === "server"
            ? t("点击后将当前副本（含未应用的修改）发送至 Prism 服务渲染，限 16 MB。")
            : t("仅在本机处理当前副本，不发送至服务端。")}
      </small>
    </>
  );
}

export function WordRenderer({draft, engine}: {draft: File; engine: Engine}) {
  const {t} = usePreferences();
  const labels = useLabels();
  const [current, setCurrent] = useState<Engine>(engine);
  const [html, setHtml] = useState("");
  const [pdf, setPdf] = useState<Blob>();
  const [failed, setFailed] = useState(false);
  const [saveFailed, setSaveFailed] = useState(false);
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    const {signal} = controller;
    setHtml("");
    setPdf(undefined);
    setFailed(false);
    void resolveRender(draft, engine, signal, setCurrent)
      .then(async (result) => {
        if (signal.aborted) return;
        if (result.name === "browser") {
          const page = await browserPaper(draft);
          if (!signal.aborted) setHtml(page);
        } else setPdf(result.blob);
      })
      .catch(() => {
        if (!signal.aborted) setFailed(true);
      });
    return () => controller.abort();
  }, [draft, engine]);
  return (
    <div>
      <strong role="status">{t("渲染引擎 · {0}", labels[current])}</strong>
      {current === "word" && pdf && <p>{t("Word 已完成分页。PDF 按页保存为图片，文字不可选。")}</p>}
      {failed ? (
        <p role="alert">{t("此引擎无法预览该文档，请返回编辑并切换引擎。")}</p>
      ) : pdf ? (
        <WordPreview studio draft={draft} rendered={pdf} filename={draft.name} />
      ) : html ? (
        <div>
          <p>{t("浏览器版仅供阅读，分页和浮动对象可能有差异。PDF 在本机生成，文字以图片保存。")}</p>
          <Button
            disabled={saving}
            onClick={async () => {
              setSaving(true);
              setSaveFailed(false);
              try {
                await saveResultBlob(await browserPdf(html), draft.name.replace(/\.docx$/i, ".pdf"));
              } catch {
                setSaveFailed(true);
              } finally {
                setSaving(false);
              }
            }}
          >
            {saving ? t("正在生成 PDF…") : t("下载 PDF")}
          </Button>
          <Button onClick={() => void saveResultBlob(draft, draft.name).catch(() => setSaveFailed(true))}>
            {t("下载 Word")}
          </Button>
          {saveFailed && <p role="alert">{t("下载失败，请检查权限或文件。")}</p>}
          <iframe
            title={t("浏览器本地预览")}
            sandbox=""
            referrerPolicy="no-referrer"
            srcDoc={html}
            style={{width: "100%", height: "70vh", border: 0}}
          />
        </div>
      ) : (
        <p>{t("加载中…")}</p>
      )}
    </div>
  );
}
