import {ArrowLeftRight, Globe, Monitor, Image as ImageIcon, CircleAlert, LoaderCircle} from "lucide-react";
import {Disclosure, DisclosureSummary, Select} from "@prism/ui";
import {useEffect, useState} from "react";
import {api, request} from "../../../api";
import {ArtifactImage} from "@shared/app/ArtifactImage";
import {artifactFilename, isImageArtifact} from "../../../shared/artifactMedia";
import {usePreferences} from "../../../preferences/Preferences";
import type {Artifact} from "../../../types";
import "./compareScreenshots.css";

type Evidence = {
  selector?: string;
  delta_px?: Record<string, number>;
  style_changes?: Record<string, {expected: string; actual: string}>;
  viewport?: {width: number; height: number};
  winning_declaration?: {source: string; line?: number; property: string; value: string};
};

export function CompareScreenshots({conversationId, agentId}: {conversationId: string; agentId: string}) {
  const {t, language} = usePreferences();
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
        setStatus("");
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
  const en = language === "en";
  if (!images.length)
    return (
      <div className="artifact-pane shot-compare">
        <div className="shot-empty" role="status">
          <div className="shot-symbol" aria-hidden="true">
            {status === "加载中…" ? (
              <LoaderCircle size={26} />
            ) : status ? (
              <CircleAlert size={26} />
            ) : (
              <>
                <Globe />
                <ArrowLeftRight size={18} />
                <Monitor />
              </>
            )}
          </div>
          <strong>{status ? t(status) : en ? "No screenshots to compare" : "暂无可对比的截图"}</strong>
          {!status && (
            <p>
              {en
                ? "Ask the agent to capture the original site and local preview at the same viewport size, then return here."
                : "请让 Agent 在相同窗口尺寸下分别截取原站和本地预览，再回到这里对比。"}
            </p>
          )}
        </div>
      </div>
    );
  return (
    <div className="artifact-pane shot-compare">
      <div className="shot-heading">
        <ArrowLeftRight size={18} aria-hidden="true" />
        <strong>{en ? "Screenshot comparison" : "截图对比"}</strong>
        <span>{en ? `${images.length} available` : `${images.length} 张可选`}</span>
      </div>
      {images.length === 1 && (
        <div role="status">
          {en ? "One more image is needed for comparison." : "当前只有一张图片，再生成一张即可对比。"}
        </div>
      )}
      <div className="shot-pair">
        {(
          [
            ["原站", left, setLeft],
            ["本地预览", right, setRight],
          ] as const
        ).map(([label, value, set]) => {
          const Icon = label === "原站" ? Globe : Monitor;
          const img = images.find((i) => i.id === value);
          return (
            <section key={label}>
              <div className="shot-picker">
                <strong>
                  <Icon size={16} aria-hidden="true" />
                  {t(label)}
                </strong>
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
              </div>
              {!img ? (
                <div className="shot-placeholder">
                  <ImageIcon size={28} aria-hidden="true" />
                  {t("选择截图")}
                </div>
              ) : (
                <div
                  className="shot-view"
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
        <section className="shot-checks">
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
        </section>
      )}
    </div>
  );
}
