import {useEffect, useState} from "react";
import {
  Alert,
  App,
  Button,
  Card,
  Empty,
  Pagination,
  Space,
  Table,
  Tag,
  Typography,
} from "../../shared/ui/kit";
import {AgentAvatar} from "../../shared/ui/AgentAvatar";
import type {TableColumnsType} from "../../shared/ui/kit";
import {Plus} from "lucide-react";
import {usePreferences} from "../../preferences/Preferences";
import {useAuth} from "../../stores/auth";
import {useUi} from "../../stores/ui";
import {useWorkspace} from "../../stores/workspace";
import {AgentEditor} from "../../features/agents/AgentEditor";
import {AgentTemplatePicker} from "../../features/agents/AgentTemplatePicker";
import {PersonaPicker} from "../../features/agents/PersonaPicker";
import type {Agent} from "../../types";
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
            <Typography.Text strong ellipsis={{tooltip: value}}>
              {value}
            </Typography.Text>
            {agent.description && (
              <Typography.Text type="secondary" ellipsis={{tooltip: agent.description}}>
                {agent.description}
              </Typography.Text>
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
        <Typography.Text code ellipsis={{tooltip: value}}>
          {value}
        </Typography.Text>
      ),
    },
    {
      title: t("技能"),
      dataIndex: "skill_names",
      key: "skill_names",
      width: 200,
      render: (names: string[]) =>
        names.length ? (
          <Space size={4} wrap>
            {names.map((name) => (
              <Tag key={name}>{name}</Tag>
            ))}
          </Space>
        ) : (
          <Typography.Text type="secondary">—</Typography.Text>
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
          <Typography.Text type="secondary">—</Typography.Text>
        ),
    },
    {
      title: t("更新时间"),
      dataIndex: "updated_at",
      key: "updated_at",
      width: 180,
      render: (value: string) => (
        <Typography.Text type="secondary">{new Date(value).toLocaleString()}</Typography.Text>
      ),
    },
    {
      title: t("操作"),
      key: "actions",
      width: 100,
      align: "right",
      render: (_, agent) => (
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
      ),
    },
  ];

  return (
    <div className="workspace-page agents-page">
      <Card
        size="small"
        className="agents-page-card"
        title={t("Agent 管理")}
        extra={
          <Space>
            <Button
              disabled={!canWrite || installingDefaults}
              loading={installingDefaults}
              onClick={() => void installDefaults()}
            >
              {t("添加默认专家")}
            </Button>
            <Button
              disabled={!canWrite}
              onClick={() => {
                setTemplateOpen(true);
              }}
            >
              {t("从模板创建")}
            </Button>
            <Button
              disabled={!canWrite}
              onClick={() => {
                setPersonaOpen(true);
              }}
            >
              {t("按人设创建")}
            </Button>
            <Button
              type="primary"
              icon={<Plus size={16} />}
              disabled={!canWrite}
              onClick={() => {
                setEditing(null);
                setOpen(true);
              }}
            >
              {t("新建 Agent")}
            </Button>
          </Space>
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
          upsert(saved);
          setActive(saved.id);
          setReloadKey((value) => value + 1);
        }}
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
