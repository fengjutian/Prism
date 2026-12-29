import {useEffect, useRef, useState} from "react";
import {App, Button, Checkbox, Input, Pagination, Tag} from "@prism/ui";
import {ChevronDown, ChevronUp, Search} from "lucide-react";
import {api} from "../../api";
import {ApiError} from "../../client/transport";
import {useAuth} from "../../stores/auth";
import {usePreferences} from "../../preferences/Preferences";
import type {Skill, SkillHubEntry, SkillPackage} from "../../types";
import {loadAll} from "./loadAll";
import "./skill-picker.css";

type Market = Awaited<ReturnType<typeof api.searchOnlineSkills>>;
type Filter = "all" | "enabled" | "disabled" | "bound" | "installed" | "local" | "market";
const keywords: Record<string, string> = {
  "accessibility-review": "无障碍 可访问性",
  architecture: "架构",
  "bug-triage": "缺陷 分类 排查",
  "chart-authoring": "图表 绘图",
  "code-review": "代码审查 评审",
  debug: "调试 排错",
  "deck-authoring": "幻灯片 演示文稿 ppt",
  "deploy-checklist": "部署 发布",
  "design-critique": "设计评审",
  "design-system": "设计系统",
  "document-authoring": "文档写作 word",
  documentation: "文档 说明",
  fastmcp: "协议 服务",
  git: "版本控制 提交",
  "implementation-planning": "实施计划 开发规划",
  "incident-response": "故障响应 应急",
  "market-research": "市场调研",
  "office-documents": "办公文档 表格 演示",
  "regression-testing": "回归测试",
  "skill-manager": "技能管理",
  standup: "站会 日报",
  "system-design": "系统设计",
  "tech-debt": "技术债",
  "testing-strategy": "测试策略",
  "ux-copy": "交互文案",
  "meeting-notes": "会议纪要",
};

export function SkillPicker({
  bound,
  onToggle,
  writable,
}: {
  bound: string[];
  onToggle: (name: string, checked: boolean) => void;
  writable: boolean;
}) {
  const {t} = usePreferences();
  const manage = useAuth((s) => s.me?.permissions.includes("write:skills"));
  const [skills, setSkills] = useState<Skill[]>([]);
  const [hub, setHub] = useState<SkillHubEntry[]>([]);
  const [filter, setFilter] = useState<Filter>("all");
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(1);
  const [market, setMarket] = useState<Market>();
  const [marketFailed, setMarketFailed] = useState(false);
  const [loading, setLoading] = useState(true);
  const [offline, setOffline] = useState(false);
  const [hubFailed, setHubFailed] = useState(false);
  const [retry, setRetry] = useState(0);
  const [installing, setInstalling] = useState("");
  const {message} = App.useApp();
  const mounted = useRef(false);
  const latest = useRef({bound, onToggle, writable});
  latest.current = {bound, onToggle, writable};
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);
  useEffect(() => {
    let stale = false;
    if (retry > 0) {
      setLoading(true);
      setOffline(false);
      setHubFailed(false);
    }
    void Promise.allSettled([
      loadAll(api.skills),
      loadAll((offset, limit) => api.skillHub(undefined, offset, limit)),
    ]).then(([installed, local]) => {
      if (stale) return;
      if (installed.status === "fulfilled") setSkills(installed.value);
      else setOffline(true);
      if (local.status === "fulfilled") setHub(local.value);
      else setHubFailed(true);
      setLoading(false);
    });
    return () => {
      stale = true;
    };
  }, [retry]);
  const query = search.trim().toLowerCase();
  const showMarket = filter === "market" || filter === "all";
  // Only send user-entered queries externally in the explicitly selected marketplace.
  const marketQuery = filter === "market" ? query : "";
  useEffect(() => {
    if (!showMarket) return;
    let stale = false;
    setMarket(undefined);
    setMarketFailed(false);
    const timer = setTimeout(
      () => {
        void api
          .searchOnlineSkills(marketQuery, page)
          .then((result) => {
            if (!stale) setMarket(result);
          })
          .catch(() => {
            if (!stale) setMarketFailed(true);
          });
      },
      marketQuery || !retry ? 250 : 0,
    );
    return () => {
      stale = true;
      clearTimeout(timer);
    };
  }, [showMarket, marketQuery, page, retry]);

  const selected = new Set(bound);
  const full = selected.size >= 20;
  const names = new Map(skills.map((skill) => [skill.name, skill]));
  const sources = new Map(skills.map((skill) => [skill.package_source, skill]));
  const local = hub.filter(
    (item) => !item.installed && !names.has(item.name) && !sources.has(`hub:${item.id}`),
  );
  const enabled = skills.filter((s) => s.enabled).length;
  const missing = bound.filter((name) => !names.has(name));
  const matches = (name: string, description: string, other = "") =>
    `${name} ${description} ${other} ${keywords[name] ?? ""}`.toLowerCase().includes(query);
  const installed = skills.filter(
    (s) =>
      matches(s.name, s.description, s.package_source) &&
      (filter === "all" ||
        filter === "installed" ||
        (filter === "enabled" && s.enabled) ||
        (filter === "disabled" && !s.enabled) ||
        (filter === "bound" && selected.has(s.name)) ||
        (filter === "local" &&
          !s.package_source?.startsWith("builtin:") &&
          !s.package_source?.startsWith("hub:skillhub-cn:"))),
  );
  const packages =
    filter === "all" || filter === "local" ? local.filter((s) => matches(s.name, s.description, s.id)) : [];
  const unavailable = filter === "bound" ? missing.filter((name) => matches(name, "")) : [];
  const online =
    market?.skills.filter(
      (item) =>
        filter === "market" ||
        (!names.has(item.name) &&
          !names.has(item.slug) &&
          !sources.has(`hub:skillhub-cn:${item.slug}:${item.version}`) &&
          matches(item.name, item.description ?? "", item.slug)),
    ) ?? [];

  async function install(key: string, action: () => Promise<SkillPackage>) {
    if (!manage || !writable || installing || full || offline) return;
    setInstalling(key);
    try {
      const skill = await action();
      if (!mounted.current) return;
      setSkills((list) =>
        [...list.filter((s) => s.id !== skill.id), skill].sort((a, b) => a.name.localeCompare(b.name)),
      );
      const current = latest.current;
      if (current.writable && current.bound.length < 20 && !current.bound.includes(skill.name))
        current.onToggle(skill.name, true);
    } catch (error) {
      if (!mounted.current) return;
      message.error(
        error instanceof ApiError && error.message
          ? t("技能安装失败：{0}", error.message)
          : t("技能安装失败，请重试。"),
      );
    } finally {
      if (mounted.current) setInstalling("");
    }
  }
  function row(
    name: string,
    description: string,
    source: string,
    skill?: Skill,
    action?: () => Promise<SkillPackage>,
    key = name,
  ) {
    const checked = selected.has(name);
    return (
      <div key={key} className="skill-choice" data-bound={checked} data-selectable={!!skill || checked}>
        <div>
          <div className="skill-choice-title">
            {skill || checked ? (
              <Checkbox
                checked={checked}
                disabled={!writable || (!checked && (full || !skill?.enabled))}
                onChange={(e) => onToggle(name, e.target.checked)}
              >
                {name}
              </Checkbox>
            ) : (
              <strong>{name}</strong>
            )}
            <span className="skill-source">{source}</span>
            {skill && !skill.enabled && <Tag color="warning">{t("已停用")}</Tag>}
          </div>
          <SkillDescription key={description} name={name} text={description || t("此技能暂无说明")} />
        </div>
        {!skill && action && (
          <Button
            size="small"
            loading={installing === key}
            disabled={!writable || !manage || full || !!installing || offline}
            title={!manage ? t("安装技能需要技能管理权限") : t("安装后将勾选技能，保存 Agent 后绑定生效。")}
            onClick={() => void install(key, action)}
          >
            {t("安装并绑定")}
          </Button>
        )}
      </div>
    );
  }
  const tabs: [Filter, string][] = [
    ["all", t("全部")],
    ["installed", t("已安装")],
    ["local", t("本地技能包")],
    ["market", t("SkillHub 技能市场")],
  ];
  const stats: [Filter, string, number][] = [
    ["enabled", t("已启用"), enabled],
    ["disabled", t("已停用"), skills.length - enabled],
    ["bound", t("已绑定"), selected.size],
  ];
  function choose(value: Filter) {
    setFilter(value);
    setPage(1);
  }
  const placeholder = filter === "market" ? t("在 SkillHub.cn 搜索") : t("搜索技能名称、描述或关键词");
  return (
    <div className="skill-picker">
      <Input
        allowClear
        prefix={<Search size={15} aria-hidden="true" />}
        maxLength={100}
        placeholder={placeholder}
        aria-label={placeholder}
        value={search}
        onChange={(e) => {
          setSearch(e.target.value);
          setPage(1);
        }}
      />
      <div className="skill-filter">
        {tabs.map(([id, label]) => (
          <Button key={id} type="text" aria-pressed={filter === id} onClick={() => choose(id)}>
            {label}
            {id === "market" && market && showMarket && ` (${market.total})`}
          </Button>
        ))}
      </div>
      <div className="skill-filter skill-stats">
        <span>{t("本地共 {0} 个", skills.length + local.length)}</span>
        {stats.map(([id, label, count]) => (
          <Button
            key={id}
            type="text"
            aria-pressed={filter === id}
            onClick={() => choose(filter === id ? "all" : id)}
          >
            {label} {count}
            {id === "bound" && " / 20"}
          </Button>
        ))}
      </div>
      {full && <small>{t("已达到 20 个技能的绑定上限")}</small>}
      {(offline || hubFailed || (showMarket && marketFailed)) && (
        <div role="alert">
          {offline && <div>{t("无法加载已安装技能")}</div>}
          {hubFailed && <div>{t("无法加载本地技能包")}</div>}
          {showMarket && marketFailed && <div>{t("无法读取 SkillHub.cn，请稍后重试")}</div>}
          <Button disabled={!!installing} onClick={() => setRetry((v) => v + 1)}>
            {t("重试")}
          </Button>
        </div>
      )}
      <div className="skill-results" key={JSON.stringify([filter, query, page])}>
        {loading ? (
          t("加载中…")
        ) : (
          <>
            {installed.map((s) =>
              row(
                s.name,
                s.description,
                s.package_source?.startsWith("builtin:")
                  ? t("内置技能")
                  : s.package_source?.startsWith("hub:skillhub-cn:")
                    ? "SkillHub.cn"
                    : s.package_source?.startsWith("hub:")
                      ? t("本地技能包")
                      : t("本地导入"),
                s,
              ),
            )}
            {unavailable.map((name) => row(name, t("当前技能未安装"), t("已绑定")))}
            {packages.map((s) =>
              row(
                s.name,
                s.description,
                t("本地技能包"),
                undefined,
                () => api.installSkillPackage(s.id),
                `local:${s.id}`,
              ),
            )}
            {showMarket && (
              <>
                {market && <div className="skill-market-heading">{t("市场结果 {0}", market.total)}</div>}
                {!market && !marketFailed && t("加载中…")}
                {online.map((s) => {
                  const skill =
                    sources.get(`hub:skillhub-cn:${s.slug}:${s.version}`) ??
                    names.get(s.name) ??
                    names.get(s.slug);
                  const version = s.version;
                  return row(
                    skill?.name ?? s.name,
                    s.description ?? "",
                    `SkillHub.cn · ${s.slug}`,
                    skill,
                    version ? () => api.installOnlineSkill(s.slug, version) : undefined,
                    `market:${s.slug}`,
                  );
                })}
                {filter === "all" && query && (
                  <Button onClick={() => choose("market")}>{t("在 SkillHub.cn 搜索")}</Button>
                )}
                {market && market.total > 20 && (!query || filter === "market") && (
                  <Pagination
                    current={page}
                    total={Math.min(market.total, 200000)}
                    pageSize={20}
                    pageSizeOptions={[20]}
                    onChange={setPage}
                  />
                )}
              </>
            )}
            {!installed.length &&
              !packages.length &&
              !unavailable.length &&
              (!showMarket || (market && !online.length)) && <p role="status">{t("没有匹配的结果")}</p>}
          </>
        )}
      </div>
      <small>{t("安装后将勾选技能，保存 Agent 后绑定生效。")}</small>
    </div>
  );
}

function SkillDescription({name, text}: {name: string; text: string}) {
  const {t} = usePreferences();
  const ref = useRef<HTMLParagraphElement>(null);
  const [expanded, setExpanded] = useState(false);
  const [overflow, setOverflow] = useState(false);

  useEffect(() => {
    const element = ref.current;
    if (!element || expanded) return;
    const measure = () => setOverflow(element.scrollHeight > element.clientHeight + 1);
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, [expanded]);

  const label = expanded ? t("收起 {0} 的技能说明", name) : t("展开 {0} 的技能说明", name);
  return (
    <div className="skill-description">
      <p ref={ref} data-expanded={expanded}>
        {text}
      </p>
      {(overflow || expanded) && (
        <Button
          type="text"
          size="small"
          title={label}
          aria-label={label}
          aria-expanded={expanded}
          onClick={() => setExpanded(!expanded)}
          icon={expanded ? <ChevronUp size={15} /> : <ChevronDown size={15} />}
        />
      )}
    </div>
  );
}
