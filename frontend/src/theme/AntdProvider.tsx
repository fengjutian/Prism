import type {ReactNode} from "react";
import {App as AntdApp, ConfigProvider, theme as antdTheme} from "antd";
import zhCN from "antd/locale/zh_CN";
import enUS from "antd/locale/en_US";
import {usePreferences} from "../preferences/Preferences";

/**
 * antd 主题桥：把现有 CSS 设计令牌（style.css 的 --accent 等）映射成 antd token，
 * 这样手写样式与组件库共用同一套颜色，暗色模式只切 algorithm。
 */
export function AntdProvider({children}:{children:ReactNode}) {
  const {language,resolvedTheme}=usePreferences();
  const dark=resolvedTheme==="dark";
  return <ConfigProvider
    locale={language==="en" ? enUS : zhCN}
    button={{autoInsertSpace:false}}
    theme={{
      algorithm: dark ? antdTheme.darkAlgorithm : antdTheme.defaultAlgorithm,
      token: {
        colorPrimary: dark ? "#6ee7c2" : "#087f5b",
        colorInfo: dark ? "#91baff" : "#285eb5",
        colorInfoBg: dark ? "#1b2c44" : "#edf4ff",
        colorInfoBorder: dark ? "#395782" : "#cadcf7",
        colorBgBase: dark ? "#101817" : "#ffffff",
        colorTextBase: dark ? "#e6efec" : "#17221f",
        colorBorder: dark ? "#344743" : "#dce5e1",
        colorBorderSecondary: dark ? "#293936" : "#e9efec",
        borderRadius: 10,
        borderRadiusLG: 16,
        fontFamily: 'Inter, "Microsoft YaHei UI", "Noto Sans SC", system-ui, sans-serif',
        fontSize: 15,
        controlHeight: 40,
        boxShadowSecondary: dark
          ? "0 16px 40px rgba(0,0,0,.28)"
          : "0 16px 40px rgba(24,52,44,.08)",
      },
      components: {
        Menu: {
          itemHeight: 36,
          itemMarginInline: 0,
          itemBorderRadius: 10,
          itemSelectedBg: dark ? "#1d3b32" : "#e7f5f0",
          itemSelectedColor: dark ? "#6ee7c2" : "#087f5b",
          itemHoverBg: dark ? "#1b2926" : "#f1f6f4",
          groupTitleColor: dark ? "#82948f" : "#7a8b86",
        },
        Card: {
          headerHeight: 52,
          headerFontSize: 15,
        },
        Table: {
          headerBg: dark ? "#182421" : "#f6f9f8",
          headerColor: dark ? "#dbe7e3" : "#33423e",
          headerBorderRadius: 10,
          rowHoverBg: dark ? "#1b2926" : "#f6faf8",
          cellPaddingBlockSM: 13,
          cellPaddingInlineSM: 14,
        },
        Button: {
          fontWeight: 600,
          primaryShadow: "none",
        },
        Input: {
          activeShadow: dark ? "0 0 0 3px rgba(110,231,194,.12)" : "0 0 0 3px rgba(8,127,91,.10)",
        },
      },
    }}>
    <AntdApp>{children}</AntdApp>
  </ConfigProvider>;
}
