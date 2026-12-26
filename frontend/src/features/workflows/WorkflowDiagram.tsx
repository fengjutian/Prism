import {Tabs} from "@prism/ui";
import {useEffect, useState} from "react";
import {usePreferences} from "../../preferences/Preferences";

export function WorkflowDiagram({source}: {source: string}) {
  const {t} = usePreferences();
  const [image, setImage] = useState<string | null>();
  useEffect(() => {
    let active = true;
    void import("beautiful-mermaid")
      .then(({renderMermaidSVG}) => {
        if (!active) return;
        // Workflow labels can contain literal newlines. Keep the source tab verbatim.
        const diagram = source.replace(/"[^"]*"/g, (label) => label.replace(/\r?\n/g, "<br/>"));
        const svg = renderMermaidSVG(diagram, {
          font: "system-ui",
          padding: 24,
          accent: "#0878bc",
          surface: "#eef7ff",
          border: "#82bce4",
        }).replace(/@import\s+url\([^)]*\);/g, "");
        setImage(`data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`);
      })
      .catch(() => {
        if (active) setImage(null);
      });
    return () => {
      active = false;
    };
  }, [source]);

  return (
    <Tabs
      className="workflow-diagram-tabs"
      lazy
      items={[
        {
          key: "workflow-preview",
          label: t("渲染"),
          children: (
            <div className="workflow-preview">
              {image === undefined ? (
                <span role="status">{t("正在渲染预览…")}</span>
              ) : image ? (
                <img src={image} alt={t("流程图")} />
              ) : (
                <span role="alert">{t("流程图渲染失败，请切换到源码查看。")}</span>
              )}
            </div>
          ),
        },
        {
          key: "workflow-source",
          label: t("源码"),
          children: <pre className="workflow-diagram">{source}</pre>,
        },
      ]}
    />
  );
}
