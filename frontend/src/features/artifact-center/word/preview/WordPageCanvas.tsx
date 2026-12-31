import {useEffect, useRef, useState} from "react";
import type {PDFDocumentProxy} from "pdfjs-dist";
import {usePreferences} from "../../../../preferences/Preferences";

export function WordPageCanvas({
  pdf,
  index,
  thumbnail = false,
  deferred = false,
  onPaint,
}: {
  pdf: PDFDocumentProxy;
  index: number;
  thumbnail?: boolean;
  deferred?: boolean;
  onPaint?: (pdf: PDFDocumentProxy) => void;
}) {
  const ref = useRef<HTMLCanvasElement>(null);
  const [failed, setFailed] = useState(false);
  const {t} = usePreferences();
  useEffect(() => {
    const canvas = ref.current;
    if (!canvas || deferred) return;
    let generation = 0;
    let cancel: (() => void) | undefined;
    function release() {
      generation++;
      cancel?.();
      cancel = undefined;
      if (canvas) {
        canvas.width = 0;
        canvas.height = 0;
      }
    }
    async function paint(target: HTMLCanvasElement) {
      const ticket = ++generation;
      const page = await pdf.getPage(index);
      if (ticket !== generation) return;
      const box = page.getViewport({scale: 1});
      target.style.aspectRatio = String(box.width / box.height);
      const viewport = page.getViewport({scale: (thumbnail ? 180 : 2000) / Math.max(box.width, box.height)});
      target.width = Math.ceil(viewport.width);
      target.height = Math.ceil(viewport.height);
      const context = target.getContext("2d");
      if (!context) throw new Error();
      const task = page.render({canvas: target, canvasContext: context, viewport});
      cancel = () => task.cancel();
      try {
        await task.promise;
        if (ticket === generation) onPaint?.(pdf);
      } finally {
        page.cleanup();
      }
    }
    function draw() {
      if (!canvas) return;
      const expected = generation + 1;
      void paint(canvas).catch(() => {
        if (expected === generation) setFailed(true);
      });
    }
    if (typeof IntersectionObserver === "undefined") {
      draw();
      return release;
    }
    const observer = new IntersectionObserver(
      ([entry]) => {
        if (entry.isIntersecting) draw();
        else release();
      },
      {rootMargin: thumbnail ? "80px" : "360px"},
    );
    observer.observe(canvas);
    return () => {
      observer.disconnect();
      release();
    };
  }, [index, pdf, thumbnail, deferred, onPaint]);
  if (failed)
    return thumbnail ? null : <p role="alert">{t("第 {0} 页渲染失败，请切换到单页重试。", index)}</p>;
  return (
    <canvas
      ref={ref}
      className={thumbnail ? "ws-thumb" : "ws-stream-page"}
      aria-hidden={thumbnail}
      aria-label={thumbnail ? undefined : t("第 {0} 页", index)}
      style={{aspectRatio: "210 / 297"}}
    />
  );
}
