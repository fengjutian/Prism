import {Disclosure, DisclosureSummary} from "@prism/ui";
import {useEffect, useState} from "react";
import {api, request} from "../../../api";
import {ArtifactImage} from "@shared/app/ArtifactImage";
import {artifactFilename, isImageArtifact} from "../../../shared/artifactMedia";
import {usePreferences} from "../../../preferences/Preferences";
import type {Artifact} from "../../../types";
import {Select} from "@prism/ui";

type Evidence = {
  selector?: string;
  delta_px?: Record<string, number>;
  style_changes?: Record<string, {expected: string; actual: string}>;
  viewport?: {width: number; height: number};
  winning_declaration?: {source: string; line?: number; property: string; value: string};
};

export function CompareScreenshots({conversationId, agentId}: {conversationId: string; agentId: string}) {
  const {t} = usePreferences();
  const [images, setImages] = useState<Artifact[]>([]);
  const [left, setLeft] = useState("");
  const [right, setRight] = useState("");
  const [checks, setChecks] = useState<Evidence[]>([]);
  const [selector, setSelector] = useState("");
  const [code, setCode] = useState("");
  const [status, setStatus] = useState("加载中…");
  const [sizes, setSizes] = useState<Record<string, string>>({});
  useEffect(() => {
    let active = true;
    api
      .artifacts({conversation_id: conversationId, limit: 200})
      .then((page) => {
        if (!active) return;
        const rows = page.items.filter((item) => isImageArtifact(item.path));
        setImages(rows);
        setStatus(rows.length < 2 ? "需要两张会话图片才能对照" : "");
      })
      .catch(() => {
        if (active) setStatus("读取产物失败");
      });
    return () => {
      active = false;
    };
  }, [conversationId]);
  const preview = images.find((img) => img.id === right);
  useEffect(() => {
    let active = true;
    setChecks([]);
    setSelector("");
    setCode("");
    if (preview)
      request<{items: Evidence[]}>(`/runs/${preview.run_id}/preview-checks`)
        .then((r) => {
          if (active) setChecks(r.items.filter((item) => item.selector));
        })
        .catch(() => {
          if (active) setCode("读取验证记录失败");
        });
    return () => {
      active = false;
    };
  }, [preview]);
  const evidence = checks.filter((c) => c.selector === selector);
  const declaration = evidence.find((c) => c.winning_declaration?.line)?.winning_declaration;
  useEffect(() => {
    let active = true;
    setCode("");
    if (declaration?.line && declaration.source.startsWith("/")) {
      const path = declaration.source.split("/").slice(2).join("/");
      const line = declaration.line;
      if (path)
        api
          .workspaceFile(agentId, path)
          .then((blob) => blob.text())
          .then((text) => {
            if (active) setCode(`${path}:${line}\n${text.split(/\r?\n/)[line - 1] ?? ""}`);
          })
          .catch(() => {
            if (active) setCode("无法读取当前 CSS 文件");
          });
    }
    return () => {
      active = false;
    };
  }, [agentId, declaration]);
  return (
    <div className="artifact-pane">
      {status && <p role="status">{t(status)}</p>}
      <div style={{display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12}}>
        {(
          [
            ["原站", left, setLeft],
            ["本地预览", right, setRight],
          ] as const
        ).map(([label, value, set]) => {
          const img = images.find((i) => i.id === value);
          return (
            <section key={label} style={{minWidth: 0}}>
              <label>
                {t(label)}{" "}
                <Select
                  value={value}
                  label={t(label)}
                  onChange={set}
                  options={[
                    {value: "", label: t("选择截图")},
                    ...images.map((image) => ({
                      value: image.id,
                      label: `${artifactFilename(image.path)} · ${image.id.slice(0, 8)}`,
                    })),
                  ]}
                />
              </label>
              {img && (
                <div
                  onLoadCapture={(event) => {
                    const element = event.target;
                    if (element instanceof HTMLImageElement)
                      setSizes((prev) => ({
                        ...prev,
                        [img.id]: `${element.naturalWidth} × ${element.naturalHeight}`,
                      }));
                  }}
                >
                  <ArtifactImage artifact={img} />
                  <small>{sizes[img.id]}</small>
                </div>
              )}
            </section>
          );
        })}
      </div>
      {sizes[left] && sizes[right] && sizes[left] !== sizes[right] && (
        <p role="status">{t("截图尺寸不同，请核对视口后再比较。")}</p>
      )}
      {preview && (
        <>
          <h4>{t("本地预览运行的布局记录")}</h4>
          {!checks.length ? (
            <p>{t("暂无已记录的元素对比")}</p>
          ) : (
            <Select
              value={selector}
              label={t("选择元素")}
              onChange={setSelector}
              options={[
                {value: "", label: t("选择元素")},
                ...[...new Set(checks.map((check) => check.selector))].flatMap((value) =>
                  value ? [{value, label: value}] : [],
                ),
              ]}
            />
          )}
          {evidence.map((row, i) => (
            <div key={i}>
              {row.viewport && (
                <small>
                  {row.viewport.width} × {row.viewport.height}
                </small>
              )}
              {Object.entries(row.delta_px ?? {}).map(([k, v]) => (
                <div key={k}>
                  {k} · {v} px
                </div>
              ))}
              {Object.entries(row.style_changes ?? {}).map(([k, v]) => (
                <div key={k}>
                  {k} · {v.expected} → {v.actual}
                </div>
              ))}
            </div>
          ))}
          {code && (
            <Disclosure>
              <DisclosureSummary>{t("查看 CSS 声明")}</DisclosureSummary>
              <pre>{code}</pre>
            </Disclosure>
          )}
        </>
      )}
    </div>
  );
}
