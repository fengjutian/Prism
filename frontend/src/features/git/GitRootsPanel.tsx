import {useCallback, useEffect, useMemo, useState} from "react";
import {useNavigate} from "react-router-dom";
import {Alert, Button, Empty, Input, Space, Table, Tabs, Tag, Typography} from "../../shared/ui/kit";
import type {TableColumnsType} from "../../shared/ui/kit";
import {ArrowRight, FolderGit2, Plus, Trash2} from "lucide-react";
import {api} from "../../api";
import type {GitRootEntry, GitRoots} from "../../types";
import {usePreferences} from "../../preferences/Preferences";
import {useAuth} from "../../stores/auth";

/**
 * 允许操作的仓库目录（平台超管）。
 *
 * 这里是**宿主机授权**：加一条路径就是允许平台读写那个目录，
 * 所以只开给平台超管，服务端也按 `require_platform_admin` 再收一道。
 * `.env` 里的条目由运维写死，界面只能看、不能删。
 */
export function GitRootsPanel({onError}: {onError: (err: unknown) => void}) {
  const {t} = usePreferences();
  const me = useAuth((state) => state.me);
  const navigate = useNavigate();
  const isPlatformAdmin = me?.platform_admin ?? false;

  const [data, setData] = useState<GitRoots | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [draft, setDraft] = useState("");

  const load = useCallback(async () => {
    try {
      setData(await api.gitRoots());
    } catch (err) {
      onError(err);
    } finally {
      setLoading(false);
    }
  }, [onError]);

  useEffect(() => {
    if (!isPlatformAdmin) {
      setLoading(false);
      return;
    }
    void load();
  }, [isPlatformAdmin, load]);

  const editable = useMemo(() => (data?.roots ?? []).filter((item) => item.source === "ui"), [data]);

  async function save(next: string[]) {
    setBusy(true);
    try {
      setData(await api.setGitRoots(next));
      setDraft("");
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  async function add() {
    const value = draft.trim();
    if (!value) return;
    await save([...editable.map((item) => item.path), value]);
  }

  async function remove(path: string) {
    await save(editable.filter((item) => item.path !== path).map((item) => item.path));
  }

  const columns: TableColumnsType<GitRootEntry> = [
    {
      title: t("目录"),
      dataIndex: "path",
      key: "path",
      ellipsis: true,
      render: (value: string) => <code>{value}</code>,
    },
    {
      title: t("类型"),
      dataIndex: "is_repo",
      key: "is_repo",
      width: 110,
      render: (value: boolean) =>
        value ? <Tag color="green">{t("git 仓库")}</Tag> : <Tag>{t("普通目录")}</Tag>,
    },
    {
      title: t("来源"),
      dataIndex: "source",
      key: "source",
      width: 140,
      render: (value: string) =>
        value === "env" ? <Tag color="blue">{t("运维配置（.env）")}</Tag> : <Tag>{t("界面添加")}</Tag>,
    },
    {
      title: "",
      key: "actions",
      width: 80,
      align: "right",
      render: (_, row) =>
        row.source === "ui" ? (
          <Button
            size="small"
            type="text"
            danger
            icon={<Trash2 size={16} />}
            aria-label={t("移除")}
            disabled={busy}
            onClick={() => void remove(row.path)}
          />
        ) : null,
    },
  ];

  if (!isPlatformAdmin) {
    return (
      <div className="workspace-page">
        <Alert
          type="warning"
          showIcon
          message={t("仓库目录只对平台超管开放")}
          description={t(
            "这些是宿主机上的绝对路径，能加一条就等于允许平台读写那个目录，所以不向普通成员开放。需要请联系平台管理员。",
          )}
        />
      </div>
    );
  }

  if (loading) {
    return (
      <div className="workspace-page">
        <div role="status" className="muted">
          {t("加载中…")}
        </div>
      </div>
    );
  }

  return (
    <div className="workspace-page git-roots-page">
      <Alert
        type="info"
        showIcon
        message={t("这里决定平台能操作哪些仓库目录")}
        description={t(
          "加进来的目录会立刻出现在「代码仓库」页。只允许绝对路径；指向仓库内的子目录时会自动向上找到仓库根。写入（暂存 / 提交）仍然需要 invoke:tools 权限。",
        )}
      />

      <Tabs
        className="workspace-tabs"
        items={[
          {
            key: "git-roots",
            label: t("允许的仓库目录"),
            children: (
              <div className="workspace-tabs-pane stack">
                <Space.Compact style={{width: "100%"}}>
                  <Input
                    value={draft}
                    onChange={(event) => setDraft(event.target.value)}
                    onPressEnter={() => void add()}
                    placeholder={t("仓库目录的绝对路径，例如 D:/github/my-repo")}
                    disabled={busy}
                  />
                  <Button
                    type="primary"
                    icon={<Plus size={16} />}
                    disabled={busy || !draft.trim()}
                    onClick={() => void add()}
                  >
                    {t("添加")}
                  </Button>
                </Space.Compact>
                <small className="muted">
                  {t("平台只接受已存在的目录。不是 git 仓库也可以先加，建好仓库后会自动识别。")}
                </small>

                <Table<GitRootEntry>
                  rowKey="path"
                  size="small"
                  columns={columns}
                  dataSource={data?.roots ?? []}
                  pagination={false}
                  scroll={{x: 640}}
                  locale={{
                    emptyText: (
                      <Empty
                        image={Empty.PRESENTED_IMAGE_SIMPLE}
                        description={t("还没有任何仓库目录，代码仓库页会显示为未开放。")}
                      />
                    ),
                  }}
                />

                {data?.enabled && (
                  <Button icon={<ArrowRight size={16} />} onClick={() => navigate("/git")}>
                    {t("前往代码仓库")}
                  </Button>
                )}
              </div>
            ),
          },
          {
            key: "git-roots-permissions",
            label: t("为什么只能由超管配置"),
            children: (
              <div className="workspace-tabs-pane">
                <Space direction="vertical" size={6}>
                  <Typography.Text type="secondary">
                    {t(
                      "平台是多租户的：一条路径写进来，所有能调用 git 工具的人都会按它操作，而暂存与提交会真的改动磁盘上的代码。",
                    )}
                  </Typography.Text>
                  <Typography.Text type="secondary">
                    {t("运维也可以直接写 .env 的 GIT_REPOSITORY_ROOTS，那条基线在这里删不掉。")}
                  </Typography.Text>
                  <Typography.Text type="secondary">
                    <FolderGit2 size={14} /> {t("配置保存在本机的 artifacts/config 下，重启后仍然有效。")}
                  </Typography.Text>
                </Space>
              </div>
            ),
          },
        ]}
      />
    </div>
  );
}
