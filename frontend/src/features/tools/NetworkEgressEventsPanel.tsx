import {Button, Empty, Inline, List, Tag, Text} from "@prism/ui";
import {useEffect, useState} from "react";
import {api} from "../../api";
import {usePreferences} from "../../preferences/Preferences";
import {time} from "../../shared/format";
import type {AuditLog} from "../../types";
import {auditViolations} from "./auditEvents";

export function NetworkEgressEventsPanel({
  active,
  onError,
}: {
  active: boolean;
  onError: (error: unknown) => void;
}) {
  const {t, language} = usePreferences();
  const [entries, setEntries] = useState<AuditLog[]>([]);
  const [loading, setLoading] = useState(false);
  const [reloadToken, setReloadToken] = useState(0);

  useEffect(() => {
    if (!active) return;
    // 按钮递增 token 触发重新加载；token 本身只作为 effect 的依赖。
    void reloadToken;
    let stale = false;
    setLoading(true);
    api
      .auditLogs({limit: 50, action: "network.egress.denied"})
      .then((page) => {
        if (!stale) setEntries(page.items);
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
  }, [active, reloadToken, onError]);

  const events = entries.flatMap((entry) =>
    auditViolations(entry).map((violation, index) => ({
      key: `${entry.id}-${index}`,
      entry,
      host: String(violation.host ?? "-"),
      port: String(violation.port ?? "-"),
      protocol: String(violation.protocol ?? ""),
      method: String(violation.method ?? ""),
      user: String(violation.user ?? ""),
      reason: String(violation.reason ?? ""),
      when: String(violation.time ?? "") || entry.created_at,
    })),
  );

  return (
    <>
      <Inline wrap style={{marginBottom: 10}}>
        <Button size="small" loading={loading} onClick={() => setReloadToken((value) => value + 1)}>
          {t("刷新")}
        </Button>
      </Inline>
      <List
        size="small"
        loading={loading}
        dataSource={events}
        locale={{
          emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t("暂无网络拒绝事件。")} />,
        }}
        renderItem={(event) => (
          <List.Item key={event.key}>
            <List.Item.Meta
              title={
                <Inline size={6} wrap>
                  <Text code>{`${event.host}:${event.port}`}</Text>
                  <Tag>{`${event.protocol} ${event.method}`.trim()}</Tag>
                  <Text type="secondary">{event.entry.resource}</Text>
                </Inline>
              }
              description={[
                event.reason,
                event.user ? `${t("任务 ID")} ${event.user}` : "",
                event.entry.run_id ?? "",
                time(event.when, language),
              ]
                .filter(Boolean)
                .join(" · ")}
            />
          </List.Item>
        )}
      />
    </>
  );
}
