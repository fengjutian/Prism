import {useMemo, useState} from "react";
import {Button, Empty, Input, List, Pagination, Select, Inline, Tag, Text, Upload} from "@prism/ui";
import {usePreferences} from "../../preferences/Preferences";
import type {MarketPlugin} from "../../types";
import {PluginIcon} from "./PluginIcon";

/** 插件市场每页条数：市场是本地目录，客户端分页即可，翻页不必再请求。 */
const MARKET_PAGE_SIZE = 10;

export function PluginMarketPanel({
  market,
  marketLoading,
  marketFailed,
  canManageMarket,
  busy,
  reloadMarket,
  uploadMarketPackage,
  installMarket,
  uninstallMarket,
  upgradePlugin,
  onSelect,
}: {
  market: MarketPlugin[];
  marketLoading: boolean;
  marketFailed: boolean;
  canManageMarket: boolean;
  busy: boolean;
  reloadMarket: () => Promise<void>;
  uploadMarketPackage: (file: File) => Promise<void>;
  installMarket: (item: MarketPlugin) => Promise<void>;
  uninstallMarket: (item: MarketPlugin) => Promise<void>;
  upgradePlugin: (item: MarketPlugin) => Promise<void>;
  onSelect: (item: MarketPlugin) => void;
}) {
  const {t} = usePreferences();
  const [marketQuery, setMarketQuery] = useState("");
  const [marketKind, setMarketKind] = useState<"all" | MarketPlugin["kind"]>("all");
  const [marketCategory, setMarketCategory] = useState("all");
  const [marketPage, setMarketPage] = useState(1);
  const [marketPageSize, setMarketPageSize] = useState(MARKET_PAGE_SIZE);

  const marketCategories = useMemo(
    () => [...new Set(market.map((item) => item.category).filter(Boolean))].sort(),
    [market],
  );

  /**
   * 市场是**本地目录**：全量拉一次，筛选在客户端做。
   * 这样输入即过滤，也不用为每次键盘输入打一次服务端；
   * 「刷新」按钮才重新扫描目录（运维刚投放了新包时用）。
   */
  const visibleMarket = useMemo(() => {
    const keyword = marketQuery.trim().toLowerCase();
    return market.filter((item) => {
      if (marketKind !== "all" && item.kind !== marketKind) return false;
      if (marketCategory !== "all" && item.category !== marketCategory) return false;
      if (!keyword) return true;
      const haystack = [
        item.id,
        item.title,
        item.summary,
        item.description,
        item.author,
        item.category,
        ...item.tags,
      ]
        .join(" ")
        .toLowerCase();
      return haystack.includes(keyword);
    });
  }, [market, marketKind, marketCategory, marketQuery]);

  // 页数会随筛选/刷新变化：当前页越界时夹到最后一页，而不是显示空白。
  const marketPageCount = Math.max(1, Math.ceil(visibleMarket.length / marketPageSize));
  const marketCurrentPage = Math.min(marketPage, marketPageCount);
  const pagedMarket = visibleMarket.slice(
    (marketCurrentPage - 1) * marketPageSize,
    marketCurrentPage * marketPageSize,
  );

  return (
    <>
      <Text as="p" type="secondary">
        {t("市场里的插件包由运维投放；安装等于把可执行代码放到服务端，只有平台超管能做。")}
      </Text>
      <Inline className="plugin-filters" wrap>
        <Input
          size="small"
          style={{flex: "1 1 240px", minWidth: 0}}
          allowClear
          placeholder={t("搜索插件（名称 / 描述 / 标签）")}
          value={marketQuery}
          onChange={(event) => {
            setMarketQuery(event.target.value);
            setMarketPage(1);
          }}
        />
        <Select
          size="small"
          style={{width: 110}}
          value={marketKind}
          onChange={(value) => {
            setMarketKind(value as "all" | MarketPlugin["kind"]);
            setMarketPage(1);
          }}
          options={[
            {value: "all", label: t("全部类型")},
            {value: "tool", label: t("工具")},
            {value: "hook", label: t("钩子")},
            {value: "skill", label: t("技能")},
          ]}
        />
        <Select
          size="small"
          style={{width: 140}}
          value={marketCategory}
          onChange={(value) => {
            setMarketCategory(String(value));
            setMarketPage(1);
          }}
          options={[
            {value: "all", label: t("全部分类")},
            ...marketCategories.map((category) => ({value: category, label: category})),
          ]}
        />
        <Button size="small" loading={marketLoading} onClick={() => void reloadMarket()}>
          {t("刷新")}
        </Button>
        {visibleMarket.length !== market.length && (
          <Text type="secondary">{t("显示 {0} / {1} 个", visibleMarket.length, market.length)}</Text>
        )}
        {canManageMarket && (
          <Upload
            accept=".zip"
            showUploadList={false}
            beforeUpload={(file) => {
              void uploadMarketPackage(file);
              return false;
            }}
          >
            <Button size="small" type="primary">{t("上传插件包")}</Button>
          </Upload>
        )}
      </Inline>
      <List
        className="plugin-grid plugin-market-grid"
        size="small"
        loading={marketLoading}
        dataSource={pagedMarket}
        locale={{
          emptyText: (
            <Empty
              image={Empty.PRESENTED_IMAGE_SIMPLE}
              description={
                marketFailed
                  ? t("插件市场加载失败，点「刷新」重试。")
                  : market.length && !visibleMarket.length
                    ? t("没有匹配的插件，换个关键词或分类试试。")
                    : t("市场里没有可用插件。")
              }
            />
          ),
        }}
        renderItem={(item) => (
          <List.Item
            actions={[
              <Button key="detail" size="small" onClick={() => onSelect(item)}>
                {t("详情")}
              </Button>,
              item.installed ? (
                <Button
                  key="uninstall"
                  size="small"
                  disabled={!canManageMarket || busy}
                  onClick={() => void uninstallMarket(item)}
                >
                  {t("卸载")}
                </Button>
              ) : (
                <Button
                  key="install"
                  size="small"
                  disabled={!canManageMarket || busy}
                  onClick={() => void installMarket(item)}
                >
                  {t("装上")}
                </Button>
              ),
              item.installed && item.upgrade_available ? (
                <Button
                  key="upgrade"
                  type="primary"
                  size="small"
                  disabled={!canManageMarket || busy}
                  onClick={() => void upgradePlugin(item)}
                >
                  {t("升级")}
                </Button>
              ) : null,
            ].filter(Boolean)}
          >
            <List.Item.Meta
              avatar={<PluginIcon id={item.id} icon={item.icon} />}
              title={
                <Inline size={6} wrap>
                  <span>{item.title}</span>
                  <Tag>v{item.version}</Tag>
                  {item.installed && <Tag color="success">{t("已装 v{0}", item.installed_version)}</Tag>}
                  {item.installed && item.upgrade_available && <Tag color="orange">{t("有新版本")}</Tag>}
                  {item.kind !== "tool" && (
                    <Tag color="blue">{item.kind === "skill" ? t("技能") : t("钩子")}</Tag>
                  )}
                </Inline>
              }
              description={
                <>
                  {item.summary || item.description || t("（无描述）")}
                  {item.author ? ` · ${item.author}` : ""}
                  {item.config_fields.length ? ` · ${t("{0} 项可配置", item.config_fields.length)}` : ""}
                  {item.tags.length ? ` · ${item.tags.join("、")}` : ""}
                </>
              }
            />
          </List.Item>
        )}
      />
      {visibleMarket.length > 0 && (
        <Pagination
          current={marketCurrentPage}
          pageSize={marketPageSize}
          total={visibleMarket.length}
          pageSizeOptions={[10, 20, 50]}
          showTotal={(count) => t("共 {0} 个插件", count)}
          onChange={(nextPage, nextSize) => {
            if (nextSize !== marketPageSize) {
              setMarketPageSize(nextSize);
              setMarketPage(1);
              return;
            }
            setMarketPage(nextPage);
          }}
        />
      )}
    </>
  );
}
