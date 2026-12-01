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
        colorPrimary: dark ? "#78d3b7" : "#176452",
        colorInfo: dark ? "#78d3b7" : "#176452",
        colorBgBase: dark ? "#121b1c" : "#ffffff",
        colorTextBase: dark ? "#e1eae8" : "#18252e",
        borderRadius: 8,
        fontFamily: 'Inter, "Microsoft YaHei UI", "Noto Sans SC", system-ui, sans-serif',
        fontSize: 14,
      },
      components: {
        Menu: {
          itemHeight: 34,
          itemMarginInline: 0,
          itemBorderRadius: 8,
          itemSelectedBg: dark ? "#233e37" : "#e3f1ec",
          itemSelectedColor: dark ? "#78d3b7" : "#176452",
          itemHoverBg: dark ? "#1f2d2c" : "#f4f6f5",
        },
      },
    }}>
    <AntdApp>{children}</AntdApp>
  </ConfigProvider>;
}
