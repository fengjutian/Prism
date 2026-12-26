import {createContext, useContext} from "react";
import type {ReactNode} from "react";

/**
 * 设计系统内的可本地化文案。
 *
 * 组件库不能依赖宿主 app 的 i18n（否则抽包就得连业务一起带走），所以这里给一份
 * 默认中文文案，宿主可通过 `<UiLocaleProvider locale={...}>` 整体替换。
 */
export type UiLocale = {
  close: string;
  confirm: string;
  cancel: string;
  clear: string;
  loading: string;
  noData: string;
  pageSize: string;
  pageSizeOption: (size: number) => string;
  prevPage: string;
  nextPage: string;
  selectPlaceholder: string;
  datePlaceholder: string;
  commandPlaceholder: string;
  commandEmpty: string;
  emptyOptions: string;
  removeOption: (label: string) => string;
  search: string;
  showPassword: string;
  hidePassword: string;
  expandOptions: string;
  copy: string;
  copied: string;
  selectAll: string;
  selectRow: string;
  refresh?: string;
  export?: string;
  selectedCount?: (count: number) => string;
  clearSearch?: string;
  send?: string;
  approve?: string;
  reject?: string;
  chooseFiles?: string;
};

export const zhCN: UiLocale = {
  close: "关闭",
  confirm: "确定",
  cancel: "取消",
  clear: "清除",
  loading: "加载中",
  noData: "暂无数据",
  pageSize: "每页条数",
  pageSizeOption: (size) => `${size} 条/页`,
  prevPage: "上一页",
  nextPage: "下一页",
  selectPlaceholder: "请选择",
  datePlaceholder: "选择日期",
  commandPlaceholder: "输入命令…",
  commandEmpty: "没有匹配的命令",
  emptyOptions: "没有可选值",
  removeOption: (label) => `移除 ${label}`,
  search: "搜索",
  showPassword: "显示密码",
  hidePassword: "隐藏密码",
  expandOptions: "展开选项",
  copy: "复制",
  copied: "已复制",
  selectAll: "全选",
  selectRow: "选择此行",
  refresh: "刷新",
  export: "导出",
  selectedCount: (count) => `已选择 ${count} 项`,
  clearSearch: "清除搜索",
  send: "发送",
  approve: "批准",
  reject: "拒绝",
  chooseFiles: "选择文件",
};

export const enUS: UiLocale = {
  close: "Close",
  confirm: "OK",
  cancel: "Cancel",
  clear: "Clear",
  loading: "Loading",
  noData: "No data",
  pageSize: "Rows per page",
  pageSizeOption: (size) => `${size} / page`,
  prevPage: "Previous page",
  nextPage: "Next page",
  selectPlaceholder: "Select…",
  datePlaceholder: "Select date",
  commandPlaceholder: "Type a command…",
  commandEmpty: "No commands found",
  emptyOptions: "No options",
  removeOption: (label) => `Remove ${label}`,
  search: "Search",
  showPassword: "Show password",
  hidePassword: "Hide password",
  expandOptions: "Expand options",
  copy: "Copy",
  copied: "Copied",
  selectAll: "Select all",
  selectRow: "Select row",
  refresh: "Refresh",
  export: "Export",
  selectedCount: (count) => `${count} selected`,
  clearSearch: "Clear search",
  send: "Send",
  approve: "Approve",
  reject: "Reject",
  chooseFiles: "Choose files",
};

const LocaleContext = createContext<UiLocale>(zhCN);

/** 覆盖设计系统文案；不包则用中文默认值。 */
export function UiLocaleProvider({locale = zhCN, children}: {locale?: UiLocale; children: ReactNode}) {
  return <LocaleContext.Provider value={locale}>{children}</LocaleContext.Provider>;
}

/** 取当前文案表；组件内部使用。 */
export function useUiLocale(): UiLocale {
  return useContext(LocaleContext);
}
