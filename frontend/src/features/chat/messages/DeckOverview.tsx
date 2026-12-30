import {Button} from "@prism/ui";
import {getDocument, GlobalWorkerOptions} from "pdfjs-dist";
import worker from "pdfjs-dist/build/pdf.worker.min.mjs?url";
import {useEffect, useState} from "react";
import {usePreferences} from "../../../preferences/Preferences";
import {useChat} from "../../../stores/chat";

GlobalWorkerOptions.workerSrc = worker;

export default function DeckOverview({id, url, close}: {id: string; url: string; close: () => void}) {
  const {t} = usePreferences();
  const [pages, setPages] = useState<string[]>([]);
  const [total, setTotal] = useState(0);
  const [selected, setSelected] = useState<number[]>([]);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let stopped = false;
    const task = getDocument({url});
    async function load() {
      const doc = await task.promise;
      if (stopped) return;
      setTotal(doc.numPages);
      const canvas = document.createElement("canvas");
      const context = canvas.getContext("2d");
      if (!context) throw new Error();
      for (let n = 1; n <= doc.numPages && !stopped; n++) {
        const page = await doc.getPage(n);
        if (stopped) return;
        const original = page.getViewport({scale: 1});
        const viewport = page.getViewport({scale: 480 / Math.max(original.width, original.height)});
        canvas.width = Math.ceil(viewport.width);
        canvas.height = Math.ceil(viewport.height);
        await page.render({canvas, canvasContext: context, viewport}).promise;
        if (stopped) return;
        const image = canvas.toDataURL("image/jpeg", 0.88);
        setPages((previous) => [...previous, image]);
        page.cleanup();
      }
    }
    void load().catch(() => {
      if (!stopped) setFailed(true);
    });
    return () => {
      stopped = true;
      void task.destroy();
    };
  }, [url]);
  return (
    <section className="deck-overview">
      <div className="deck-overview-tools">
        <span aria-live="polite">
          {t("已预览 {0}/{1} 页，已选 {2} 页", pages.length, total, selected.length)}
        </span>
        <Button disabled={!selected.length} onClick={() => setSelected([])}>
          {t("清空选页")}
        </Button>
        <Button
          type="primary"
          disabled={!selected.length}
          onClick={() => {
            const chat = useChat.getState();
            const prompt = t(
              "请用 ppt.regenerate_slide 仅重新设计 PPT 产物 {0} 的第 {1} 页，保留其他页面和原文件。重新检查全稿后交付副本。",
              id,
              selected.join(", "),
            );
            chat.setInput([chat.input, prompt].filter(Boolean).join("\n"));
            close();
          }}
        >
          {t("将重做要求填入聊天框")}
        </Button>
      </div>
      {failed && <span role="alert">{t("缩略图加载失败，请切换回整稿预览。")}</span>}
      <div className="deck-overview-grid">
        {pages.map((src, index) => {
          const n = index + 1;
          return (
            <Button
              key={n}
              aria-pressed={selected.includes(n)}
              aria-label={t("选择第 {0} 页", n)}
              onClick={() =>
                setSelected((prev) =>
                  prev.includes(n) ? prev.filter((x) => x !== n) : [...prev, n].sort((a, b) => a - b),
                )
              }
            >
              <img alt="" src={src} />
              <span>{n}</span>
            </Button>
          );
        })}
      </div>
    </section>
  );
}
