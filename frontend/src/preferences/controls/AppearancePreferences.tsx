import {Check} from "lucide-react";
import {RadioGroup, RadioGroupItem, Tabs} from "@prism/ui";
import {usePreferences} from "../Preferences";
import {ThemePicker} from "../theme/ThemePicker";
import type {FontFamily, Language} from "../translator";

type PreferenceOption<Value extends string> = {
  value: Value;
  label: string;
  lang?: string;
  description?: string;
};

function PreferenceOptionCard<Value extends string>({option}: {option: PreferenceOption<Value>}) {
  return (
    <label className="appearance-option">
      <RadioGroupItem value={option.value} />
      <span className="appearance-option-copy">
        <span className="appearance-option-label" lang={option.lang}>
          {option.label}
        </span>
        {option.description && <small>{option.description}</small>}
      </span>
      <Check size={17} aria-hidden="true" />
    </label>
  );
}

function PreferenceCards<Value extends string>({
  label,
  value,
  options,
  onChange,
}: {
  label: string;
  value: Value;
  options: readonly PreferenceOption<Value>[];
  onChange: (value: Value) => void;
}) {
  return (
    <RadioGroup
      className="appearance-options"
      aria-label={label}
      value={value}
      onValueChange={(next) => {
        if (next) onChange(next as Value);
      }}
    >
      {options.map((option) => (
        <PreferenceOptionCard key={option.value} option={option} />
      ))}
    </RadioGroup>
  );
}

export function AppearancePreferences() {
  const {t, language, fontFamily, synced, setLanguage, setFontFamily} = usePreferences();

  const languageOptions: PreferenceOption<Language>[] = [
    {
      value: "zh-CN",
      label: "简体中文",
      lang: "zh-CN",
      description: t("界面与提示信息使用简体中文。"),
    },
    {
      value: "en",
      label: "English",
      lang: "en",
      description: t("界面与提示信息使用英文。"),
    },
  ];

  const fontOptions: PreferenceOption<FontFamily>[] = [
    {value: "system", label: t("系统默认"), description: t("使用操作系统默认字体。")},
    {value: "inter", label: "Inter", description: t("适合英文与数字界面。")},
    {value: "noto-sans-sc", label: t("思源黑体"), description: t("优化中英文混排。")},
  ];

  const sections = [
    {
      key: "language",
      label: t("语言"),
      content: (
        <div className="appearance-pane">
          <PreferenceCards
            label={t("语言")}
            value={language}
            onChange={setLanguage}
            options={languageOptions}
          />
        </div>
      ),
    },
    {
      key: "theme",
      label: t("主题"),
      content: (
        <div className="appearance-pane">
          <ThemePicker />
        </div>
      ),
    },
    {
      key: "font",
      label: t("界面字体"),
      content: (
        <div className="appearance-pane">
          <PreferenceCards
            label={t("界面字体")}
            value={fontFamily}
            onChange={setFontFamily}
            options={fontOptions}
          />
        </div>
      ),
    },
  ];

  return (
    <Tabs
      className="settings-preferences"
      lazy
      size="small"
      tabBarExtraContent={
        <span className="appearance-sync-status" role="status">
          <span className={`status-dot${synced ? " is-online" : ""}`} aria-hidden="true" />
          {synced ? t("已同步到服务端") : t("当前只保存在这台设备的浏览器里")}
        </span>
      }
      items={sections.map(({key, label, content}) => ({
        key: `appearance-${key}`,
        label,
        children: content,
      }))}
    />
  );
}
