import {Eye} from "lucide-react";
import {OfficePreview} from "./OfficePreview";
import {Button} from "@prism/ui";
import {useState, useEffect, useRef} from "react";
import {fetchArtifactBlob, saveResultBlob} from "../api";
import {usePreferences} from "../preferences/Preferences";
import {useUi} from "../stores/ui";
import {isTauri} from "./runtime";

export function OfficeExport({file, artifactId, name}: {file?: File; artifactId?: string; name: string}) {
  const {t} = usePreferences();
  const [busy, setBusy] = useState<"preview" | "export">();
  const [preview, setPreview] = useState<Blob>();
  const version = useRef<{name: string; file?: File; artifactId?: string} | undefined>(undefined);
  useEffect(() => {
    version.current = {name, file, artifactId};
    setPreview(undefined);
    setBusy(undefined);
    return () => {
      version.current = undefined;
    };
  }, [name, file, artifactId]);
  const format = name.match(/\.(docx|pptx|xlsx|vsdx)$/i)?.[1].toLowerCase();
  if (!isTauri() || !format || (!file && !artifactId)) return null;
  async function convert(action: "preview" | "export") {
    if (!format || busy) return;
    const request = version.current;
    setBusy(action);
    try {
      const blob = file ?? (artifactId ? await fetchArtifactBlob(artifactId) : undefined);
      if (!blob || request !== version.current) return;
      if (blob.size > 16 * 1024 * 1024) {
        useUi.getState().setError(t("本地预览和导出仅支持不超过 16 MB 的文件。"));
        return;
      }
      let output: Blob;
      if (format === "docx") {
        const {detectEngines, resolveRender} = await import(
          "../features/artifact-center/word/rendering/wordRendering"
        );
        const [engine] = await detectEngines();
        if (!engine) throw new Error("NO_ENGINE");
        const result = await resolveRender(
          new File([blob], name),
          engine,
          new AbortController().signal,
          () => {},
        );
        if (!result.blob) throw new Error("NO_PDF");
        output = result.blob;
      } else {
        const {invoke} = await import("@tauri-apps/api/core");
        const pdf = await invoke<ArrayBuffer>("export_office_pdf", await blob.arrayBuffer(), {
          headers: {"x-prism-format": format},
        });
        output = new Blob([pdf], {type: "application/pdf"});
      }
      if (request !== version.current) return;
      if (action === "preview") setPreview(output);
      else await saveResultBlob(output, name.replace(/\.[^.]+$/, ".pdf"));
    } catch (error) {
      if (request !== version.current) return;
      useUi
        .getState()
        .setError(
          error === "OFFICE_BUSY"
            ? t("请稍后重试，已有本地文档正在转换。")
            : error === "RENDER_TIMEOUT"
              ? t("本地导出超时")
              : t("本地导出失败，请检查 Office 安装、文件内容及文档占用情况。"),
        );
    } finally {
      if (request === version.current) setBusy(undefined);
    }
  }
  return (
    <>
      <Button disabled={!!busy} onClick={() => void convert("export")}>
        {busy === "export" ? t("本地导出中…") : t("原稿导出 PDF")}
      </Button>
      <Button
        disabled={!!busy}
        title={t("原稿预览（本地）")}
        aria-label={t("原稿预览（本地）")}
        icon={<Eye size={16} />}
        onClick={() => void convert("preview")}
      />
      {busy === "preview" && <span role="status">{t("正在生成本地预览…")}</span>}
      {preview && <OfficePreview name={name} blob={preview} close={() => setPreview(undefined)} />}
    </>
  );
}
