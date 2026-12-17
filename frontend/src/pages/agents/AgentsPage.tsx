import {useEffect, useState} from "react";
import {Alert, App, Button, Card, Empty, Pagination, Inline, Table, Tag, Text, Tooltip} from "@prism/ui";
import {AgentAvatar} from "@shared/app/AgentAvatar";
import type {TableColumnsType} from "@prism/ui";
import {Plus} from "lucide-react";
import {usePreferences} from "../../preferences/Preferences";
import {useAuth} from "../../stores/auth";
import {useUi} from "../../stores/ui";
import {useWorkspace} from "../../stores/workspace";
import {AgentEditor} from "../../features/agents/AgentEditor";
import {AgentShareModal} from "../../features/agents/AgentShareModal";
import {AgentTemplatePicker} from "../../features/agents/AgentTemplatePicker";
import {PersonaPicker} from "../../features/agents/PersonaPicker";
import type {Agent, BridgeAgentGroup} from "../../types";
import {api} from "../../api";

const DEFAULT_PAGE_SIZE = 10;

export function AgentsPage() {
  const {t, language} = usePreferences();
  const locale = language === "en" ? "en" : "zh";
  const {message} = App.useApp();
  const upsert = useWorkspace((state) => state.upsert);
  const setActive = useWorkspace((state) => state.setActive);
  const me = useAuth((state) => state.me);
  const handleError = useUi((state) => state.handle);
  const [editing, setEditing] = useState<Agent | null>(null);
  const [open, setOpen] = useState(false);
  const [sharing, setSharing] = useState<Agent | null>(null);
  const [shareOpen, setShareOpen] = useState(false);
  const [templateOpen, setTemplateOpen] = useState(false);
  const [personaOpen, setPersonaOpen] = useState(false);
  const [installingDefaults, setInstallingDefaults] = useState(false);

  // **服务端分页**：Agent 会越装越多（一键默认专家就 22 个），一次拉全量既慢又没必要。
  // 页大小与页码都在查询里带上，`total` 由后端返回，前端不猜。
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(DEFAULT_PAGE_SIZE);
  const [items, setItems] = useState<Agent[]>([]);
  const [total, setTotal] = useState(0);
  const [pageLoading, setPageLoading] = useState(true);
  // 增删改之后让它 +1，触发当前页重新查询（不重置页码）。
  const [reloadKey, setReloadKey] = useState(0);
  // 远程（另一台实例）的 Agent：单列一组，只读。Bridge 未开启时接口 403，静默降级。
  const [remoteGroups, setRemoteGroups] = useState<BridgeAgentGroup[]>([]);

  // biome-ignore lint/correctness/useExhaustiveDependencies: reloadKey 是刷新信号，效果体内不读它
  useEffect(() => {
    let stale = false;
    api
      .bridgeAgents()
      .then((groups) => {
        if (!stale) setRemoteGroups(groups);
      })
      .catch(() => {
        if (!stale) setRemoteGroups([]);
      });
    return () => {
      stale = true;
    };
  }, [reloadKey]);

  const canWrite = me?.permissions.includes("write:agents") ?? false;

  // biome-ignore lint/correctness/useExhaustiveDependencies: reloadKey 是增删改后的重查信号，不重置页码
  useEffect(() => {
    let stale = false;
    setPageLoading(true);
    api
      .agents((page - 1) * pageSize, pageSize)
      .then((res) => {
        if (stale) return;
        setItems(res.items);
        setTotal(res.total);
        // 当前页被装满了新数据挤到后面（例如在最后一页删/改）时，退回最后一个有效页。
        const lastPage = Math.max(1, Math.ceil(res.total / pageSize));
        if (page > lastPage) setPage(lastPage);
      })
      .catch((error) => {
        if (!stale) handleError(error);
      })
      .finally(() => {
        if (!stale) setPageLoading(false);
      });
    return () => {
      stale = true;
    };
  }, [page, pageSize, reloadKey, handleError]);

  /**
   * 一键安装模板库里标了 default_expert 的专家（含从 Octop 搬来的整批角色）。
   * 装多少个、装哪些由后端模板库决定，前端不维护名单；同名已存在的由服务端跳过，
   * 所以重复点是「补齐」，不会造出 `写作助手-2`。
   */
  async function installDefaults() {
    if (!canWrite || installingDefaults) return;
    setInstallingDefaults(true);
    try {
      const result = await api.installDefaultExperts(locale);
      let hasActiveAgent = Boolean(useWorkspace.getState().activeAgentId);
      for (const agent of result.created) {
        upsert(agent);
        if (!hasActiveAgent) {
          setActive(agent.id);
          hasActiveAgent = true;
        }
      }
      message.success(result.created.length ? t("默认专家已添加。") : t("默认专家已经在列表里了。"));
      // 新装的排在最前面：回到第一页并重查。
      if (result.created.length) {
        setPage(1);
        setReloadKey((value) => value + 1);
      }
    } catch (error) {
      handleError(error);
    } finally {
      setInstallingDefaults(false);
    }
  }

  const columns: TableColumnsType<Agent> = [
    {
      title: t("名称"),
      dataIndex: "name",
      key: "name",
      width: 260,
      render: (value: string, agent) => (
        <div className="agent-identity">
          {/* seed 用 agent.id 而不是名字：改名后头像不变，用户才认得出是同一个 Agent */}
          <AgentAvatar agent={agent} size={38} shape="square" className="agent-identity-avatar" />
          <div className="agent-identity-text">
            <Text strong ellipsis={{tooltip: value}}>
              {value}
            </Text>
            {agent.description && (
              <Text type="secondary" ellipsis={{tooltip: agent.description}}>
                {agent.description}
              </Text>
            )}
          </div>
        </div>
      ),
    },
    {
      title: t("模型"),
      dataIndex: "model",
      key: "model",
      width: 180,
      render: (value: string) => (
        <Text code ellipsis={{tooltip: value}}>
          {value}
        </Text>
      ),
    },
    {
      title: t("技能"),
      dataIndex: "skill_names",
      key: "skill_names",
      width: 200,
      render: (names: string[]) =>
        names.length ? (
          <div className="agent-skills-cell">
            {names.map((name) => (
              <Tooltip key={name} title={name}>
                <span className="ui-tooltip-anchor">
                  <Tag>{name}</Tag>
                </span>
              </Tooltip>
            ))}
          </div>
        ) : (
          <Text type="secondary">—</Text>
        ),
    },
    {
      title: t("能力"),
      key: "capabilities",
      width: 110,
      render: (_, agent) =>
        agent.supports_image_input ? (
          <Tag color="processing">{t("图片输入")}</Tag>
        ) : (
          <Text type="secondary">—</Text>
        ),
    },
    {
      title: t("更新时间"),
      dataIndex: "updated_at",
      key: "updated_at",
      width: 180,
      render: (value: string) => <Text type="secondary">{new Date(value).toLocaleString()}</Text>,
    },
    {
      title: t("操作"),
      key: "actions",
      width: 100,
      align: "right",
      render: (_, agent) => (
        <Inline size={0}>
          <Button
            type="link"
            disabled={!canWrite}
            onClick={() => {
              setEditing(agent);
              setOpen(true);
            }}
          >
            {t("编辑")}
          </Button>
          <Button
            type="link"
            onClick={() => {
              setSharing(agent);
              setShareOpen(true);
            }}
          >
            {t("共享")}
          </Button>
        </Inline>
      ),
    },
  ];

  return (
    <div className="workspace-page agents-page">
      {remoteGroups.some((group) => group.agents.length > 0) && (
        <Card
          size="small"
          className="agents-page-card"
          title={t("远程 Agent")}
          extra={<Tag color="blue">{t("只读")}</Tag>}
        >
          {/* 远程 Agent 单列一组：不与本地混排，避免「点了编辑发现改的是别人机器」。 */}
          <Inline direction="vertical" style={{width: "100%"}} size="small">
            {remoteGroups
              .filter((group) => group.agents.length > 0)
              .map((group) => (
                <div key={group.connection_id}>
                  <Inline size={6} wrap>
                    <Tag>{group.connection_name}</Tag>
                    {group.agents.map((remote) => (
                      <Tag key={remote.id} color="processing">
                        {remote.name || remote.remote_id}
                      </Tag>
                    ))}
                  </Inline>
                  <Text as="p" type="secondary" style={{margin: "4px 0 0"}}>
                    {t("来自另一台实例，只能使用，不能编辑或删除。")}
                  </Text>
                </div>
              ))}
          </Inline>
        </Card>
      )}
      <Card
        size="small"
        className="agents-page-card"
        title={t("Agent 管理")}
        extra={
          <Inline>
            <Button
              size="small"
              disabled={!canWrite || installingDefaults}
              loading={installingDefaults}
              onClick={() => void installDefaults()}
            >
              {t("添加默认专家")}
            </Button>
            <Button
              size="small"
              disabled={!canWrite}
              onClick={() => {
                setTemplateOpen(true);
              }}
            >
              {t("从模板创建")}
            </Button>
            <Button
              size="small"
              disabled={!canWrite}
              onClick={() => {
                setPersonaOpen(true);
              }}
            >
              {t("按人设创建")}
            </Button>
            <Button
              type="primary"
              size="small"
              icon={<Plus size={14} />}
              disabled={!canWrite}
              onClick={() => {
                setEditing(null);
                setOpen(true);
              }}
            >
              {t("新建 Agent")}
            </Button>
          </Inline>
        }
      >
        {!canWrite && (
          <Alert
            type="info"
            showIcon
            style={{marginBottom: 12}}
            message={t("当前角色只能查看 Agent，编辑需要 write:agents 权限。")}
          />
        )}
        <div className="agents-page-table" key={`${page}:${pageSize}`}>
          <Table<Agent>
            rowKey="id"
            size="small"
            columns={columns}
            dataSource={items}
            loading={pageLoading}
            scroll={{x: 1030}}
            pagination={false}
            locale={{
              emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t("还没有 Agent。")} />,
            }}
          />
        </div>
        {total > 0 && (
          <Pagination
            current={page}
            pageSize={pageSize}
            total={total}
            showTotal={(count) => (locale === "en" ? `${count} agents` : `共 ${count} 个`)}
            onChange={(nextPage, nextSize) => {
              if (nextSize !== pageSize) {
                setPageSize(nextSize);
                setPage(1);
                return;
              }
              setPage(nextPage);
            }}
          />
        )}
      </Card>

      <AgentEditor
        agent={editing}
        open={open}
        onClose={() => setOpen(false)}
        onError={handleError}
        onSaved={(saved) => {
          // 列表按 created_at 倒序，新建的落在第一页第一条：正停在别的页时先回第一页，
          // 否则刚建完的 Agent 在表格里看不到。
          const isNew = !useWorkspace.getState().agents.some((item) => item.id === saved.id);
          upsert(saved);
          setActive(saved.id);
          if (isNew) setPage(1);
          setReloadKey((value) => value + 1);
        }}
      />

      {/* 共享是按组的资源级授权：管理组员的入口在「组织 → 用户组」。 */}
      <AgentShareModal
        agent={sharing}
        open={shareOpen}
        canManage={canWrite}
        onClose={() => setShareOpen(false)}
        onError={handleError}
      />

      {/* 人设同理：创建完直接进编辑器接着调。 */}
      <PersonaPicker
        open={personaOpen}
        onClose={() => setPersonaOpen(false)}
        onError={handleError}
        onCreated={(saved) => {
          upsert(saved);
          setActive(saved.id);
          setEditing(saved);
          setOpen(true);
          setPage(1);
          setReloadKey((value) => value + 1);
        }}
      />

      {/* 从模板创建完直接打开编辑器：模板给的是角色设定，具体怎么用还得自己调。 */}
      <AgentTemplatePicker
        open={templateOpen}
        onClose={() => setTemplateOpen(false)}
        onError={handleError}
        onCreated={(saved) => {
          upsert(saved);
          setActive(saved.id);
          setEditing(saved);
          setOpen(true);
          setPage(1);
          setReloadKey((value) => value + 1);
        }}
      />
    </div>
  );
}
