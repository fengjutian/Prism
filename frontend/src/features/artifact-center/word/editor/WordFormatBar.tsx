import {Button, Select} from "@prism/ui";
import {AlignLeft, AlignCenter, AlignRight, AlignJustify, Bold, Italic} from "lucide-react";
import {usePreferences} from "../../../../preferences/Preferences";
import type {WordFormat} from "../document/docxEditing";

export function WordFormatBar({
  format,
  selection,
  hasRanges,
  disabled,
  onChange,
}: {
  format: WordFormat;
  selection: boolean;
  hasRanges: boolean;
  disabled: boolean;
  onChange: (format: WordFormat, patch?: WordFormat) => void;
}) {
  const {t} = usePreferences();
  const fonts = ["宋体", "微软雅黑", "黑体", "仿宋", "楷体", "Arial", "Calibri", "Times New Roman"];
  const update = (patch: WordFormat) => {
    const next = {...format, ...patch};
    for (const key of Object.keys(next) as (keyof WordFormat)[])
      if (next[key] === undefined) delete next[key];
    onChange(next, patch);
  };
  return (
    <div className="ws-actions" role="group" aria-label={selection ? t("选区格式") : t("整段格式")}>
      <Select
        size="small"
        disabled={disabled}
        aria-label={t("字体")}
        value={format.family ?? "inherit"}
        style={{width: 142}}
        options={[
          {label: t("字体沿用原稿"), value: "inherit"},
          ...fonts.map((value) => ({value, label: value})),
        ]}
        onChange={(value) => update({family: value === "inherit" ? undefined : value})}
      />
      <Select
        size="small"
        disabled={disabled}
        aria-label={t("字号")}
        value={format.size ?? 0}
        style={{width: 126}}
        options={[
          {label: t("字号沿用原稿"), value: 0},
          ...[9, 10, 10.5, 11, 12, 14, 15, 16, 18, 20, 22, 24, 26, 28, 32, 36, 42].map((value) => ({
            value,
            label: t("{0} 磅", value),
          })),
        ]}
        onChange={(value) => update({size: value || undefined})}
      />
      {(
        [
          ["bold", t("加粗"), Bold],
          ["italic", t("斜体"), Italic],
        ] as const
      ).map(([key, label, Icon]) => (
        <Button
          key={key}
          disabled={disabled}
          size="small"
          title={label}
          aria-label={label}
          aria-pressed={format[key] ?? "mixed"}
          type={format[key] ? "primary" : "default"}
          onClick={() => update({[key]: format[key] === undefined ? true : format[key] ? false : undefined})}
        >
          <Icon size={15} />
          {format[key] === false && t("关")}
        </Button>
      ))}
      {(
        [
          ["left", t("左对齐"), AlignLeft],
          ["center", t("居中对齐"), AlignCenter],
          ["right", t("右对齐"), AlignRight],
          ["both", t("两端对齐"), AlignJustify],
        ] as const
      ).map(([value, label, Icon]) => (
        <Button
          key={value}
          disabled={disabled}
          size="small"
          title={label}
          aria-label={label}
          aria-pressed={format.align === value}
          type={format.align === value ? "primary" : "default"}
          onClick={() => update({align: format.align === value ? undefined : value})}
        >
          <Icon size={15} />
        </Button>
      ))}
      <Button
        size="small"
        disabled={disabled || (!hasRanges && !Object.keys(format).length)}
        onClick={() => onChange({})}
      >
        {selection ? t("清除选区格式") : t("沿用原稿格式")}
      </Button>
      <small>{t("选中文字可单独设置字体、字号、粗斜体。对齐始终作用于整段。")}</small>
    </div>
  );
}
