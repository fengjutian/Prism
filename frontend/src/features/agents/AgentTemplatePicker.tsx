import {useEffect, useMemo, useState} from "react";
import {
  AudioLines,
  Bot,
  BriefcaseBusiness,
  CodeXml,
  Gamepad2,
  GraduationCap,
  Handshake,
  Headphones,
  ListChecks,
  LockKeyhole,
  Map as MapIcon,
  Megaphone,
  Mic,
  Package,
  Palette,
  Radar,
  Scale,
  Send,
  Shield,
  Target,
  Users,
  Wallet,
  type LucideIcon,
} from "lucide-react";
import {App, Button, Empty, Input, List, Modal, Select, Space, Tag, Typography} from "@prism/ui";
import {api} from "../../api";
import type {Agent, AgentTemplate, AgentTemplateDivision} from "../../types";
import {usePreferences} from "../../preferences/Preferences";

const divisionIcons: Record<string, LucideIcon> = {
  academic: GraduationCap,
  design: Palette,
  engineering: CodeXml,
  finance: Wallet,
  "game-development": Gamepad2,
  gis: MapIcon,
  hr: Users,
  legal: Scale,
  marketing: Megaphone,
  "paid-media": Target,
  product: BriefcaseBusiness,
  "project-management": ListChecks,
  sales: Handshake,
  security: Shield,
  "spatial-computing": Radar,
  "supply-chain": Package,
  support: Headphones,
  testing: ListChecks,
};

const roleIcons: Record<string, LucideIcon> = {
  "🎙": Mic,
  "📡": Send,
  "🎧": AudioLines,
  "🔒": LockKeyhole,
};

function TemplateIcon({template}: {template: AgentTemplate}) {
  const symbol = template.emoji?.replace(/\uFE0F/g, "");
  const Icon = (symbol ? roleIcons[symbol] : undefined) ?? divisionIcons[template.division] ?? Bot;
  return (
    <span className="agent-template-picker-icon" aria-hidden="true">
      <Icon size={16} strokeWidth={1.8} />
    </span>
  );
}

/**
 * 从模板创建 Agent。
 *
 * 模板是随代码发布的角色定义（两百多个），创建出来的是**普通的 Agent**：
 * 可编辑、可绑技能、可被 spawn_subagent 派活。模板本身不产生任何执行能力。
 */
export function AgentTemplatePicker({
  open,
  onClose,
  onCreated,
  onError,
}: {
  open: boolean;
  onClose: () => void;
  onCreated: (agent: Agent, truncated: boolean) => void;
  onError: (error: unknown) => void;
}) {
  const {t, language} = usePreferences();
  const {message} = App.useApp();
  const [templates, setTemplates] = useState<AgentTemplate[]>([]);
  const [divisions, setDivisions] = useState<AgentTemplateDivision[]>([]);
  const [loading, setLoading] = useState(false);
  const [division, setDivision] = useState<string | undefined>(undefined);
  const [query, setQuery] = useState("");
  const [selected, setSelected] = useState<AgentTemplate | null>(null);
  const [name, setName] = useState("");
  const [creating, setCreating] = useState(false);

  // 模板语言跟界面语言走：英文界面看英文角色名。
  const locale = language === "en" ? "en" : "zh";

  // biome-ignore lint/correctness/useExhaustiveDependencies: onError 只在失败时透传，父组件可能每次渲染重建，纳入依赖会导致重复拉取
  useEffect(() => {
    if (!open) return;
    setSelected(null);
    setQuery("");
    setDivision(undefined);
    setName("");
    let stale = false;
    setLoading(true);
    api
      .agentTemplates(locale)
      .then((page) => {
        if (stale) return;
        setTemplates(page.templates);
        setDivisions(page.divisions);
      })
      .catch(onError)
      .finally(() => {
        if (!stale) setLoading(false);
      });
    return () => {
      stale = true;
    };
  }, [open, locale]);

  // 列表在本地过滤：两百多个模板一次取回，改关键字不用再打一次接口。
  const filtered = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return templates.filter((item) => {
      if (division && item.division !== division) return false;
      if (!needle) return true;
      return (
        item.name.toLowerCase().includes(needle) ||
        item.description.toLowerCase().includes(needle) ||
        item.slug.toLowerCase().includes(needle)
      );
    });
  }, [templates, division, query]);

  const divisionLabel = (id: string) => divisions.find((item) => item.id === id)?.label ?? id;

  async function create() {
    if (!selected) return;
    setCreating(true);
    try {
      const result = await api.instantiateAgentTemplate(selected.slug, {
        locale,
        name: name.trim() || undefined,
      });
      if (result.truncated) {
        // 上限由服务端给（这次截断到多少，直接说清楚），不在前端写死。
        const limit = result.system_prompt_max_chars;
        message.warning(
          limit ? t("模板正文过长，已截断到 {0} 字符。", String(limit)) : t("模板正文过长，已按上限截断。"),
        );
      } else {
        message.success(t("已按模板创建 Agent。"));
      }
      onCreated(result.agent, result.truncated);
      onClose();
    } catch (error) {
      onError(error);
    } finally {
      setCreating(false);
    }
  }

  return (
    <Modal
      open={open}
      onCancel={onClose}
      width={780}
      footer={null}
      className="agent-template-picker"
      title={t("从模板创建 Agent")}
    >
      <Space direction="vertical" size={12} style={{width: "100%"}} className="agent-template-picker-content">
        <div className="agent-template-picker-filters">
          <Select
            allowClear
            value={division}
            onChange={setDivision}
            placeholder={t("全部分类")}
            options={divisions.map((item) => ({value: item.id, label: item.label}))}
          />
          <Input
            allowClear
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder={t("搜索角色名称或描述")}
          />
        </div>

        <div className="agent-template-picker-grid">
          <div className="agent-template-picker-list">
            <List
              size="small"
              dataSource={filtered}
              locale={{
                emptyText: loading ? (
                  <Typography.Text type="secondary">{t("加载中…")}</Typography.Text>
                ) : (
                  <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t("没有匹配的模板。")} />
                ),
              }}
              renderItem={(item) => (
                <List.Item
                  onClick={() => {
                    setSelected(item);
                    setName(item.name);
                  }}
                  style={{
                    cursor: "pointer",
                    background: selected?.slug === item.slug ? "rgba(22,119,255,0.12)" : undefined,
                  }}
                >
                  <List.Item.Meta
                    avatar={<TemplateIcon template={item} />}
                    title={
                      <Space size={6} className="agent-template-picker-item-title">
                        <Typography.Text strong>{item.name}</Typography.Text>
                        <Tag bordered={false}>{divisionLabel(item.division)}</Tag>
                      </Space>
                    }
                    description={
                      <Typography.Text type="secondary" ellipsis={{tooltip: item.description}}>
                        {item.description}
                      </Typography.Text>
                    }
                  />
                </List.Item>
              )}
            />
          </div>

          <div className="agent-template-picker-preview">
            {selected ? (
              <Space direction="vertical" size={10} style={{width: "100%"}}>
                <Space size={8} className="agent-template-picker-preview-title">
                  <TemplateIcon template={selected} />
                  <Typography.Text strong>{selected.name}</Typography.Text>
                </Space>
                <Typography.Paragraph type="secondary" style={{marginBottom: 0}}>
                  {selected.description}
                </Typography.Paragraph>
                {selected.vibe && <Typography.Text type="secondary">{selected.vibe}</Typography.Text>}
                {/* 专家元数据：创建前就说清楚这个角色会带什么，
                    别让用户建完才发现多出两个子 Agent。 */}
                {(selected.bundled_subagents?.length ?? 0) > 0 && (
                  <div>
                    <Typography.Text type="secondary">{t("会连带创建 {0} 个子代理：")}</Typography.Text>
                    <Space size={4} wrap>
                      {selected.bundled_subagents?.map((item) => (
                        <Tag key={item} bordered={false}>
                          {item}
                        </Tag>
                      ))}
                    </Space>
                  </div>
                )}
                {(selected.bundled_skills?.length ?? 0) > 0 && (
                  <div>
                    <Typography.Text type="secondary">{t("会自动绑定技能：")}</Typography.Text>
                    <Space size={4} wrap>
                      {selected.bundled_skills?.map((item) => (
                        <Tag key={item} bordered={false}>
                          {item}
                        </Tag>
                      ))}
                    </Space>
                  </div>
                )}
                {(selected.bundled_tools?.length ?? 0) > 0 && (
                  <div>
                    <Typography.Text type="secondary">{t("需要以下工具并会自动绑定：")}</Typography.Text>
                    <Space size={4} wrap>
                      {selected.bundled_tools?.map((item) => (
                        <Tag key={item} bordered={false}>
                          {item}
                        </Tag>
                      ))}
                    </Space>
                  </div>
                )}
                {(selected.quick_prompts?.length ?? 0) > 0 && (
                  <div>
                    <Typography.Text type="secondary">{t("聊天页会显示 {0} 条快捷提示")}</Typography.Text>
                  </div>
                )}
              </Space>
            ) : (
              <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t("先从左边挑一个角色模板。")} />
            )}
          </div>
        </div>

        <div className="agent-picker-actions">
          <Input
            value={name}
            onChange={(event) => setName(event.target.value)}
            placeholder={t("Agent 名称（默认用模板名）")}
            disabled={!selected}
          />
          <Button type="primary" onClick={() => void create()} loading={creating} disabled={!selected}>
            {t("创建")}
          </Button>
        </div>
      </Space>
    </Modal>
  );
}
