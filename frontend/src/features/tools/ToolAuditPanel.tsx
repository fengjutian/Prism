import {Button, Empty, Input, List, Select, Space, Tag, Typography} from "@prism/ui";
import {useEffect, useState} from "react";
import {api} from "../../api";
import {usePreferences} from "../../preferences/Preferences";
import {time} from "../../shared/format";
import type {AuditLog, AuditVerifyResult} from "../../types";

export function ToolAuditPanel({active, onError}: {active: boolean; onError: (error: unknown) => void}) {
  const {t, language} = usePreferences();
  const [audits, setAudits] = useState<AuditLog[]>([]);
  const [auditActions, setAuditActions] = useState<string[]>([]);
  const [auditActionsLoaded, setAuditActionsLoaded] = useState(false);
  const [auditAction, setAuditAction] = useState<string | undefined>(undefined);
  const [auditResource, setAuditResource] = useState("");
  const [chain, setChain] = useState<AuditVerifyResult | null>(null);
  const [verifying, setVerifying] = useState(false);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (!active) return;
    let stale = false;
    setLoading(true);
    api
      .auditLogs({limit: 50, action: auditAction, resource: auditResource.trim() || undefined})
      .then((page) => {
        if (!stale) setAudits(page.items);
      })
      .catch((error) => {
        if (!stale) onError(error);
      })
      .finally(() => {
        if (!stale) setLoading(false);
      });
    return () => {
      stale = true;
    };
  }, [active, auditAction, auditResource, onError]);

  useEffect(() => {
    if (!active || auditActionsLoaded) return;
    setAuditActionsLoaded(true);
    api
      .auditActions()
      .then(setAuditActions)
      .catch(() => setAuditActions([]));
  }, [active, auditActionsLoaded]);

  /** 链校验：合规最关心的「记录有没有被改过」，结论要能直接看见。 */
  async function verifyChain() {
    setVerifying(true);
    try {
      setChain(await api.verifyAudit());
    } catch (err) {
      onError(err);
    } finally {
      setVerifying(false);
    }
  }

  return (
    <>
      <Typography.Title level={5} style={{marginTop: 20}}>
        {t("最近审计")}
      </Typography.Title>
      <Space wrap style={{marginBottom: 10}}>
        <Select
          value={auditAction}
          onChange={(value) => setAuditAction(value as string | undefined)}
          allowClear
          style={{minWidth: 200}}
          placeholder={t("按动作前缀筛选")}
          options={auditActions.map((action) => ({value: action, label: action}))}
        />
        <Input
          value={auditResource}
          onChange={(event) => setAuditResource(event.target.value)}
          placeholder={t("按资源前缀筛选，例如 tool:echo")}
          style={{width: 240}}
          allowClear
        />
        <Button loading={verifying} onClick={() => void verifyChain()}>
          {t("校验审计链")}
        </Button>
        {chain &&
          (chain.valid ? (
            <Tag color="success">{t("链完整（已校验 {0} 条）", chain.checked)}</Tag>
          ) : (
            <Tag color="error">{t("链在第 {0} 条断裂：{1}", chain.broken_at ?? "?", chain.reason ?? "")}</Tag>
          ))}
      </Space>
      <List
        size="small"
        loading={loading}
        dataSource={audits}
        locale={{
          emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t("暂无审计记录。")} />,
        }}
        renderItem={(entry) => (
          <List.Item>
            <List.Item.Meta
              title={
                <span>
                  <Typography.Text code>{entry.action}</Typography.Text>{" "}
                  {entry.decision ? (
                    <Tag color={entry.decision === "deny" ? "error" : "success"}>{entry.decision}</Tag>
                  ) : (
                    <Tag>-</Tag>
                  )}{" "}
                  {entry.resource}
                </span>
              }
              description={`${entry.actor} · ${time(entry.created_at, language)}`}
            />
          </List.Item>
        )}
      />
    </>
  );
}
