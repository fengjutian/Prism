import {Button} from "@prism/ui";
import {useState} from "react";
import {fetchArtifactBlob, saveResultBlob} from "../api";
import {usePreferences} from "../preferences/Preferences";
import {useUi} from "../stores/ui";
import {isTauri} from "./runtime";

export function OfficeExport({file, artifactId, name}: {file?: File; artifactId?: string; name: string}) {
  const {t} = usePreferences();
  const [busy, setBusy] = useState(false);
  const format = name.match(/\.(docx|pptx|xlsx|vsdx)$/i)?.[1].toLowerCase();
  if (!isTauri() || !format || (!file && !artifactId)) return null;
  async function convert() {
    if (!format || busy) return;
    setBusy(true);
    try {
      const blob = file ?? (artifactId ? await fetchArtifactBlob(artifactId) : undefined);
      if (!blob) return;
      if (blob.size > 16 * 1024 * 1024) {
        useUi.getState().setError(t("本地导出仅支持不超过 16 MB 的文件。"));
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
      await saveResultBlob(output, name.replace(/\.[^.]+$/, ".pdf"));
    } catch (error) {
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
      setBusy(false);
    }
  }
  return (
    <Button disabled={busy} onClick={() => void convert()}>
      {busy ? t("本地导出中…") : t("原稿导出 PDF")}
    </Button>
  );
}
