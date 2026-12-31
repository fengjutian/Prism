import {Button, Modal} from "@prism/ui";
import {ZoomIn, ZoomOut} from "lucide-react";
import type {PDFDocumentProxy} from "pdfjs-dist";
import {useEffect, useState} from "react";
import {saveResultBlob} from "../api";
import {WordPageCanvas} from "../features/artifact-center/word/preview/WordPageCanvas";
import {usePreferences} from "../preferences/Preferences";
import {useUi} from "../stores/ui";
import "./officePreview.css";

export function OfficePreview({name, blob, close}: {name: string; blob: Blob; close: () => void}) {
  const {t} = usePreferences();
  const [pdf, setPdf] = useState<PDFDocumentProxy>();
  const [failed, setFailed] = useState(false);
  const [page, setPage] = useState(1);
  const [zoom, setZoom] = useState(100);
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    let stopped = false;
    let destroy: (() => void) | undefined;
    async function load() {
      const [engine, worker, data] = await Promise.all([
        import("pdfjs-dist"),
        import("pdfjs-dist/build/pdf.worker.min.mjs?url"),
        blob.arrayBuffer(),
      ]);
      if (stopped) return;
      engine.GlobalWorkerOptions.workerSrc = worker.default;
      const task = engine.getDocument({data});
      destroy = () => void task.destroy().catch(() => {});
      const doc = await task.promise;
      if (!stopped) setPdf(doc);
    }
    void load().catch(() => {
      if (!stopped) setFailed(true);
    });
    return () => {
      stopped = true;
      destroy?.();
    };
  }, [blob]);
  async function save() {
    setSaving(true);
    try {
      await saveResultBlob(blob, name.replace(/\.[^.]+$/, ".pdf"));
    } catch (error) {
      useUi.getState().handle(error);
    } finally {
      setSaving(false);
    }
  }
  return (
    <Modal open width="min(1120px, 94vw)" title={name} onCancel={close} footer={null}>
      <div className="native-preview-tools">
        {pdf && (
          <>
            <Button disabled={page === 1} onClick={() => setPage(page - 1)}>
              {t("上一页")}
            </Button>
            <span aria-live="polite">
              {page} / {pdf.numPages}
            </span>
            <Button disabled={page === pdf.numPages} onClick={() => setPage(page + 1)}>
              {t("下一页")}
            </Button>
            <Button
              aria-label={t("缩小画布")}
              icon={<ZoomOut size={16} />}
              disabled={zoom <= 50}
              onClick={() => setZoom(zoom - 25)}
            />
            <Button type="text" aria-label={t("重置缩放")} onClick={() => setZoom(100)}>
              {zoom}%
            </Button>
            <Button
              aria-label={t("放大画布")}
              icon={<ZoomIn size={16} />}
              disabled={zoom >= 300}
              onClick={() => setZoom(zoom + 25)}
            />
          </>
        )}
        <Button type="primary" disabled={saving} onClick={() => void save()}>
          {t("保存 PDF")}
        </Button>
      </div>
      {failed ? (
        <p role="alert">{t("无法显示本地预览，请尝试导出 PDF。")}</p>
      ) : pdf ? (
        <div className="native-preview-body" key={page}>
          <div style={{width: `${zoom}%`, height: `${zoom}%`, marginInline: "auto"}}>
            <WordPageCanvas pdf={pdf} index={page} />
          </div>
        </div>
      ) : (
        <p role="status">{t("加载中…")}</p>
      )}
    </Modal>
  );
}
