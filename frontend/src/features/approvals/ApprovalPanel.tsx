import {useEffect, useState} from "react";
import {Button, Card, Empty, List, Space, Tabs, Tag, Typography} from "../../shared/ui/kit";
import {api} from "../../api";
import type {Approval} from "../../types";
import {time} from "../../shared/format";
import {usePreferences} from "../../preferences/Preferences";

const approvalTabs = [
  {key: "pending", label: "待审批"},
  {key: "approved", label: "已批准"},
  {key: "rejected", label: "已拒绝"},
  {key: "expired", label: "已过期"},
];

export function ApprovalPanel({
  onError,
  onChanged,
}: {
  onError: (err: unknown) => void;
  onChanged?: () => void;
}) {
  const {t, language} = usePreferences();
  const [items, setItems] = useState<Approval[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [activeTab, setActiveTab] = useState("pending");
  const [revision, setRevision] = useState(0);

  // biome-ignore lint/correctness/useExhaustiveDependencies: revision 是手动刷新信号，效果体内无需读取
  useEffect(() => {
    let current = true;
    api
      .approvals(activeTab)
      .then((page) => {
        if (current) setItems(page.items);
      })
      .catch((err) => {
        if (current) onError(err);
      })
      .finally(() => {
        if (current) setLoading(false);
      });
    return () => {
      current = false;
    };
  }, [activeTab, revision, onError]);

  function reload() {
    setLoading(true);
    setRevision((value) => value + 1);
  }

  async function decide(item: Approval, action: "approve" | "reject") {
    setBusy(true);
    try {
      if (action === "approve") await api.approve(item.id);
      else await api.reject(item.id, t("前端拒绝"));
      reload();
      onChanged?.();
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="workspace-page">
      <Tabs
        className="workspace-tabs"
        activeKey={activeTab}
        onChange={(key) => {
          if (key === activeTab) return;
          setItems([]);
          setLoading(true);
          setActiveTab(key);
        }}
        items={approvalTabs.map(({key, label}) => ({
          key,
          label: t(label),
          children:
            key === activeTab ? (
              <div className="workspace-tabs-pane">
                <Space wrap style={{marginBottom: 12}}>
                  <Button onClick={reload} disabled={busy || loading}>
                    {t("刷新")}
                  </Button>
                </Space>
                {activeTab === "pending" && (
                  <Typography.Paragraph type="secondary">
                    {t(
                      "标记了「需要审批」的工具，在真正执行前会停下来等人确认。 批准后工具执行，并从检查点续跑同一次运行；拒绝则把结果告诉模型，让它自行收尾。",
                    )}
                  </Typography.Paragraph>
                )}

                <List
                  loading={loading}
                  dataSource={items}
                  locale={{
                    emptyText: (
                      <Empty
                        image={Empty.PRESENTED_IMAGE_SIMPLE}
                        description={t(
                          activeTab === "pending" ? "没有待审批的调用。" : "没有此状态的审批记录。",
                        )}
                      />
                    ),
                  }}
                  renderItem={(item) => (
                    <Card
                      className="approval-card"
                      size="small"
                      style={{marginBottom: 12}}
                      title={<b>{item.tool_name}</b>}
                      extra={
                        <Typography.Text type="secondary">{time(item.created_at, language)}</Typography.Text>
                      }
                    >
                      <Space wrap style={{marginBottom: 8}}>
                        <Tag color="blue">
                          {t("第")} {item.current_step != null ? item.current_step + 1 : 1}/
                          {item.total_steps ?? 1} {t("步")}
                          {item.current_step_title ? ` · ${item.current_step_title}` : ""}
                        </Tag>
                        {item.expires_at && (
                          <Tag color="orange">
                            {t("截止")} {time(item.expires_at, language)}
                          </Tag>
                        )}
                      </Space>
                      <pre className="approval-args">{JSON.stringify(item.arguments, null, 2)}</pre>
                      {activeTab === "pending" ? (
                        <Space wrap>
                          <Button
                            type="primary"
                            disabled={busy || loading}
                            onClick={() => void decide(item, "approve")}
                          >
                            {(item.current_step ?? 0) + 1 < (item.total_steps ?? 1)
                              ? t("批准本步")
                              : t("批准并执行")}
                          </Button>
                          <Button disabled={busy || loading} onClick={() => void decide(item, "reject")}>
                            {t("拒绝")}
                          </Button>
                        </Space>
                      ) : (
                        <Space wrap>
                          {item.decided_at && (
                            <Typography.Text type="secondary">
                              {time(item.decided_at, language)}
                            </Typography.Text>
                          )}
                          {item.decided_by && <Typography.Text>{item.decided_by}</Typography.Text>}
                          {item.reason && <Typography.Text>{item.reason}</Typography.Text>}
                        </Space>
                      )}
                    </Card>
                  )}
                />
              </div>
            ) : null,
        }))}
      />
    </div>
  );
}
