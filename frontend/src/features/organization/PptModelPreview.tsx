import {Select, Tag} from "@prism/ui";
import {ImagePlus, ScanEye} from "lucide-react";
import {usePreferences} from "../../preferences/Preferences";
import "./ppt-model-preview.css";

export function PptModelPreview({kind}: {kind: "image" | "review"}) {
  const {t} = usePreferences();
  const image = kind === "image";
  const Icon = image ? ImagePlus : ScanEye;
  const title = image ? t("AI 生图服务") : t("独立视觉评审模型");
  const model = image ? t("生图模型") : t("评审模型");
  const steps = image
    ? [t("提取页面配图需求"), t("生成无文字插图"), t("引用图片产物排版")]
    : [t("渲染幻灯片"), t("检查层级、对齐与可读性"), t("输出逐页评分和修改建议")];

  return (
    <section className="ppt-model-preview" aria-label={title}>
      <header>
        <Icon size={22} aria-hidden="true" />
        <h3>{title}</h3>
        <Tag>{t("仅预览")}</Tag>
      </header>
      <p>
        {image
          ? t("根据 PPT 页面的配图需求生成插图，供排版时使用。")
          : t("由独立于制作模型的视觉模型检查渲染后的幻灯片，逐页给出评分和修改建议。")}
      </p>
      <div className="ppt-model-fields">
        <div>
          <span>{t("模型供应商")}</span>
          <Select disabled options={[]} aria-label={t("模型供应商")} placeholder={t("选择模型供应商")} />
        </div>
        <div>
          <span>{model}</span>
          <Select
            disabled
            options={[]}
            aria-label={model}
            placeholder={image ? t("选择支持图片生成的模型") : t("选择支持图片输入的模型")}
          />
        </div>
      </div>
      <p className="muted">{t("此页面尚未接入配置服务，无法读取或保存设置。")}</p>
      <h4>{image ? t("配图流程") : t("评审流程")}</h4>
      <ol>
        {steps.map((step) => (
          <li key={step}>{step}</li>
        ))}
      </ol>
    </section>
  );
}
