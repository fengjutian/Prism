import {useEffect, useState} from "react";
import {api} from "../../api";
import {usePreferences} from "../../preferences/Preferences";
import {Button, Dialog} from "../../shared/ui/controls";
import {Button as KitButton} from "../../shared/ui/kit";
import {VisibleWatermark} from "../../shared/ui/VisibleWatermark";

export function KnowledgeOriginal({
  baseId,
  id,
  name,
  pageNumber,
}: {
  baseId: string;
  id: string;
  name: string;
  pageNumber?: number | null;
}) {
  const {t} = usePreferences();
  const [open, setOpen] = useState(false);
  const [file, setFile] = useState<{url: string; filename: string; type: string} | null>();
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    let url: string | undefined;
    setFile(undefined);
    setFailed(false);
    void api
      .knowledgeOriginal(baseId, id, name, controller.signal)
      .then((result) => {
        if (controller.signal.aborted) return;
        if (!result) {
          setFile(null);
          return;
        }
        url = URL.createObjectURL(result.blob);
        setFile({url, filename: result.filename, type: result.blob.type});
      })
      .catch(() => {
        if (controller.signal.aborted) return;
        setFailed(true);
      });
    return () => {
      controller.abort();
      if (url) URL.revokeObjectURL(url);
    };
  }, [open, baseId, id, name]);

  return (
    <>
      <KitButton size="small" onClick={() => setOpen(true)}>
        {t("查看原件")}
      </KitButton>
      <Dialog open={open} wide title={t("查看原件")} closeLabel={t("关闭")} onOpenChange={setOpen}>
        {failed && <p role="status">{t("原件加载失败")}</p>}
        {!failed && file === undefined && <p role="status">{t("正在加载原件")}</p>}
        {file === null && <p role="status">{t("原件不可用，可重新上传文件。")}</p>}
        {file && (
          <>
            {file.type.startsWith("image/") && (
              <div className="watermark-host">
                <img src={file.url} alt={file.filename} className="knowledge-original-image" />
                <VisibleWatermark scope={name} />
              </div>
            )}
            <div className="knowledge-original-actions">
              {file.type === "application/pdf" && (
                <a
                  href={pageNumber ? `${file.url}#page=${pageNumber}` : file.url}
                  target="_blank"
                  rel="noopener noreferrer"
                >
                  {pageNumber ? t("打开 PDF 第 {0} 页", pageNumber) : t("打开 PDF")}
                </a>
              )}
              <a href={file.url} download={file.filename}>
                {t("下载原件")}
              </a>
              <Button onClick={() => setOpen(false)}>{t("关闭")}</Button>
            </div>
          </>
        )}
      </Dialog>
    </>
  );
}
