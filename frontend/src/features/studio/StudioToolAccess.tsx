import {Alert, Button, Empty, Inline, Input, Select, Spin, Tag} from "@prism/ui";
import {RefreshCw} from "lucide-react";
import {useState} from "react";
import {api} from "../../api";
import {usePreferences} from "../../preferences/Preferences";
import type {AgentTool} from "../../types";
import type {ToolsSnapshot} from "./AgentStudio";

interface Props {
  agent: {id: string; name: string};
  writable: boolean;
  snapshot?: ToolsSnapshot;
  refresh: () => void;
}

export function StudioToolAccess({agent, writable, snapshot, refresh}: Props) {
  const {t} = usePreferences();
  const [query, search] = useState("");
  const [filter, select] = useState("all");
  const [pending, confirm] = useState<AgentTool>();
  const [saving, save] = useState(false);
  const [error, fail] = useState("");
  const [saved, record] = useState<AgentTool>();
  const items = snapshot?.items ?? [];
  const allowed = items.filter((tool) => tool.enabled && tool.allowed).length;
  const busy = !snapshot || snapshot.loading || saving;
  const keyword = query.trim().toLowerCase();
  const visible = items.filter((tool) => {
    const status = !tool.enabled ? "off" : tool.allowed ? "allow" : "deny";
    return (
      (filter === "all" || filter === status) &&
      [tool.name, tool.description, tool.execution_type].some((value) =>
        value.toLowerCase().includes(keyword),
      )
    );
  });
  const current = saved && items.find((tool) => tool.name === saved.name);
  async function apply(tool: AgentTool) {
    if (!writable || busy || !tool.enabled || tool.policy_blocked || !items.includes(tool)) return;
    save(true);
    fail("");
    record(undefined);
    try {
      await api.createPolicyRule({
        agent_id: agent.id,
        tool_name: tool.name,
        effect: tool.allowed ? "deny" : "allow",
        priority: 100,
      });
      record(tool);
      confirm(undefined);
      refresh();
    } catch (reason) {
      fail(reason instanceof Error ? reason.message : t("授权规则保存失败"));
    } finally {
      save(false);
    }
  }
  return (
    <section className="studio-access">
      <div className="studio-tools-head">
        <div>
          <h3>
            {t("工具权限")}{" "}
            {snapshot && !snapshot.error && (
              <small>
                {t("已放行")} {allowed} / {items.length}
              </small>
            )}
          </h3>
          <small className="muted">
            {writable
              ? t("仅修改当前 Agent 的策略，确认后立即保存。实际调用仍受目录隔离和其他策略限制。")
              : t("仅可查看。修改工具权限需要 write:policy 权限。")}
          </small>
        </div>
        <Button
          size="small"
          disabled={busy}
          icon={<RefreshCw size={14} />}
          onClick={() => {
            confirm(undefined);
            record(undefined);
            fail("");
            refresh();
          }}
        >
          {t("刷新")}
        </Button>
      </div>
      <div className="studio-access-search">
        <Input
          aria-label={t("搜索工具")}
          placeholder={t("搜索工具名称、描述或类型")}
          value={query}
          onChange={(e) => {
            search(e.target.value);
            confirm(undefined);
          }}
        />
        <Select
          value={filter}
          onChange={(value) => {
            select(value);
            confirm(undefined);
          }}
          options={[
            {value: "all", label: t("全部工具")},
            {value: "deny", label: t("未放行")},
            {value: "allow", label: t("已放行")},
            {value: "off", label: t("已停用")},
          ]}
        />
      </div>
      {error && <Alert type="error" message={error} />}
      {saved && current !== saved && !busy && !snapshot?.error && (
        <div role="status" className="studio-access-result">
          {saved.name} ·{" "}
          {current?.enabled && current.allowed !== saved.allowed
            ? current.allowed
              ? t("已放行")
              : t("已拒绝")
            : t("规则已保存，但权限变更未生效。请检查其他策略或工具状态。")}
        </div>
      )}
      {!snapshot || (snapshot.loading && !items.length) ? (
        <div className="studio-loading">
          <Spin />
        </div>
      ) : snapshot.error ? (
        <Alert
          type="error"
          message={(saved ? t("规则已保存。") : "") + t("工具清单加载失败：{0}", snapshot.error)}
        />
      ) : (
        <section
          key={JSON.stringify([query, filter])}
          className="studio-tool-list"
          aria-busy={snapshot.loading}
          aria-label={t("工具权限")}
        >
          {!visible.length && <Empty description={t("没有匹配的工具")} />}
          {visible.map((tool) => (
            <div key={tool.name} className="studio-tool">
              <div className="studio-tool-copy">
                <b>{tool.name}</b>
                <small>{tool.description}</small>
                {tool.enabled && !tool.allowed && tool.reason && (
                  <small>
                    {tool.policy_blocked && tool.name === "shell.exec"
                      ? t("目录隔离已拦截命令执行。请配置禁网的 Docker 或 gVisor 执行器。预览网站请授权 workspace.preview.start。")
                      : tool.reason}
                  </small>
                )}
              </div>
              <Inline size={8} className="studio-tool-tags" wrap>
                <Tag>{tool.execution_type}</Tag>
                <Tag color={!tool.enabled ? undefined : tool.allowed ? "success" : "warning"}>
                  {!tool.enabled ? t("已停用") : tool.allowed ? t("已放行") : t("未放行")}
                </Tag>
                {writable && tool.enabled && !tool.policy_blocked && (
                  <Button
                    size="small"
                    disabled={busy}
                    onClick={() => {
                      confirm(tool);
                      fail("");
                      record(undefined);
                    }}
                  >
                    {tool.allowed ? t("拒绝") : t("授权")}
                  </Button>
                )}
              </Inline>
              {writable && pending === tool && (
                <div className="studio-access-confirm">
                  <span>
                    {agent.name} ·{" "}
                    {tool.allowed ? t("确认拒绝调用 {0}？", tool.name) : t("确认允许调用 {0}？", tool.name)}
                  </span>
                  <Inline>
                    <Button size="small" disabled={saving} onClick={() => confirm(undefined)}>
                      {t("取消")}
                    </Button>
                    <Button size="small" type="primary" loading={saving} onClick={() => void apply(tool)}>
                      {tool.allowed ? t("确认拒绝") : t("确认授权")}
                    </Button>
                  </Inline>
                </div>
              )}
            </div>
          ))}
        </section>
      )}
    </section>
  );
}
