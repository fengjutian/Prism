import {Button, Descriptions, Empty, Input, List, Modal, Select, Inline, Tag, Text} from "@prism/ui";
import {useEffect, useState} from "react";
import {api} from "../../api";
import {usePreferences} from "../../preferences/Preferences";
import {time} from "../../shared/format";
import type {AuditLog, AuditVerifyResult} from "../../types";

interface AuditViolation {
  time?: unknown;
  protocol?: unknown;
  method?: unknown;
  user?: unknown;
  host?: unknown;
  port?: unknown;
  reason?: unknown;
}

function auditViolations(entry: AuditLog): AuditViolation[] {
  const raw = entry.detail?.violations;
  if (!Array.isArray(raw)) return [];
  return raw.filter(
    (item): item is AuditViolation => typeof item === "object" && item !== null && !Array.isArray(item),
  );
}

function AuditDetail({entry}: {entry: AuditLog}) {
  const {t} = usePreferences();
  const violations = auditViolations(entry);
  return (
    <>
      <Descriptions
        items={[
          {key: "action", label: t("动作"), children: <Text code>{entry.action}</Text>},
          {
            key: "decision",
            label: t("决策"),
            children: entry.decision ? (
              <Tag color={entry.decision === "deny" ? "error" : "success"}>{entry.decision}</Tag>
            ) : (
              "-"
            ),
          },
          {key: "resource", label: t("资源"), children: entry.resource},
          {key: "actor", label: t("执行者"), children: entry.actor},
          {key: "reason", label: t("原因"), children: entry.reason || "-"},
        ]}
      />
      {violations.length > 0 ? (
        <>
          <Text strong>{t("网络拒绝事件")}</Text>
          <List
            size="small"
            dataSource={violations}
            renderItem={(violation) => (
              <List.Item>
                <List.Item.Meta
                  title={
                    <Inline size={6} wrap>
                      <Text code>{`${String(violation.host ?? "-")}:${String(violation.port ?? "-")}`}</Text>
                      <Tag>
                        {`${String(violation.protocol ?? "")} ${String(violation.method ?? "")}`.trim()}
                      </Tag>
                    </Inline>
                  }
                  description={[
                    violation.reason,
                    violation.user ? `${t("任务 ID")} ${String(violation.user)}` : undefined,
                    violation.time,
                  ]
                    .filter(Boolean)
                    .map(String)
                    .join(" · ")}
                />
              </List.Item>
            )}
          />
        </>
      ) : entry.detail ? (
        <pre className="tool-result-json" style={{whiteSpace: "pre-wrap", wordBreak: "break-word"}}>
          {JSON.stringify(entry.detail, null, 2)}
        </pre>
      ) : null}
    </>
  );
}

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
  const [selectedAudit, setSelectedAudit] = useState<AuditLog | null>(null);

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
      <Inline wrap style={{marginBottom: 10}}>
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
      </Inline>
      <List
        size="small"
        loading={loading}
        dataSource={audits}
        locale={{
          emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t("暂无审计记录。")} />,
        }}
        renderItem={(entry) => (
          <List.Item
            actions={[
              <Button key="detail" size="small" onClick={() => setSelectedAudit(entry)}>
                {t("详情")}
              </Button>,
            ]}
          >
            <List.Item.Meta
              title={
                <span>
                  <Text code>{entry.action}</Text>{" "}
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
      <Modal
        open={selectedAudit !== null}
        title={t("审计详情")}
        onCancel={() => setSelectedAudit(null)}
        footer={null}
        width={760}
      >
        {selectedAudit ? <AuditDetail entry={selectedAudit} /> : null}
      </Modal>
    </>
  );
}
