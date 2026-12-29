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
  const [mode, setMode] = useState<AgentTool["shell_mode"]>();
  const [runtime, setRuntime] = useState<AgentTool["shell_runtime"]>();
  const [modeSaved, setModeSaved] = useState(false);
  const selectedMode =
    mode ?? snapshot?.items.find((tool) => tool.name === "shell.exec")?.shell_mode ?? undefined;
  const desktopMode = selectedMode === "local" || selectedMode === "native";
  const containerMode = selectedMode === "isolated" || selectedMode === "workspace";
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
  async function saveShell(tool: AgentTool) {
    if (!writable || busy || !tool.shell_mode || !items.includes(tool)) return;
    save(true);
    fail("");
    confirm(undefined);
    record(undefined);
    setModeSaved(false);
    try {
      await api.saveShellSettings(agent.id, mode ?? tool.shell_mode, runtime ?? tool.shell_runtime ?? "node");
      setMode(undefined);
      setRuntime(undefined);
      setModeSaved(true);
      refresh();
    } catch (reason) {
      fail(reason instanceof Error ? reason.message : t("授权规则保存失败"));
    } finally {
      save(false);
    }
  }
  async function apply(tool: AgentTool) {
    if (!writable || busy || !tool.enabled || tool.policy_blocked || !items.includes(tool)) return;
    save(true);
    fail("");
    record(undefined);
    try {
      await api.changeToolAccess(agent.id, [tool.name], tool.allowed ? "deny" : "allow");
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
                {tool.blocking_reasons?.includes("scope_disabled") ? (
                  <small>{t("已禁用工具")}</small>
                ) : tool.allowed && tool.bound === false ? (
                  <small>{t("已放行，未绑定")}</small>
                ) : tool.allowed && tool.available === false ? (
                  <small>{t("缺少运行依赖")}</small>
                ) : null}
                {!tool.shell_mode && <small>{tool.description}</small>}
                {tool.shell_mode && (
                  <>
                    <Inline wrap size={8}>
                      <Select
                        aria-label={t("Shell 执行模式")}
                        disabled={!writable || busy}
                        value={containerMode ? "container" : selectedMode}
                        onChange={(value) => {
                          setMode(value === "container" ? "isolated" : (value as AgentTool["shell_mode"]));
                          setModeSaved(false);
                        }}
                        options={[
                          {value: "disabled", label: t("禁止执行")},
                          {value: "local", label: t("本机受控执行（桌面推荐）")},
                          {value: "native", label: t("系统沙箱")},
                          {value: "container", label: t("Docker 容器")},
                        ]}
                      />
                      {containerMode && (
                        <Select
                          aria-label={t("容器工作目录")}
                          disabled={!writable || busy}
                          value={selectedMode}
                          onChange={(value) => {
                            setMode(value as AgentTool["shell_mode"]);
                            setModeSaved(false);
                          }}
                          options={[
                            {value: "isolated", label: t("临时目录")},
                            {value: "workspace", label: t("挂载授权项目")},
                          ]}
                        />
                      )}
                      {selectedMode === "workspace" && (
                        <Select
                          aria-label={t("容器环境")}
                          disabled={!writable || busy}
                          value={runtime ?? tool.shell_runtime ?? "node"}
                          onChange={(value) => {
                            setRuntime(value as AgentTool["shell_runtime"]);
                            setModeSaved(false);
                          }}
                          options={[
                            {value: "node", label: "Node.js"},
                            {value: "python", label: t("默认镜像（Python）")},
                          ]}
                        />
                      )}
                      {writable && (
                        <Button size="small" disabled={busy} onClick={() => void saveShell(tool)}>
                          {desktopMode ? t("保存并测试") : t("确认保存模式")}
                        </Button>
                      )}
                    </Inline>
                    {selectedMode === "local" && (
                      <Alert
                        type="warning"
                        message={t(
                          "每条命令都需审批。程序以本机账户运行，可访问工作目录以外的文件、联网和修改系统设置。仅用于可信项目。",
                        )}
                      />
                    )}
                    {selectedMode === "native" && (
                      <small>
                        {t(
                          "系统沙箱限制网络和文件访问，允许修改项目。部分本机程序可能不可用。每条命令都需审批。",
                        )}
                      </small>
                    )}
                    {selectedMode === "isolated" && (
                      <small>{t("在一次性容器内运行，不挂载项目。需要启用容器执行器。")}</small>
                    )}
                    {selectedMode === "workspace" && (
                      <small>
                        {t(
                          "命令可读取、修改和删除目录内所有文件，包括隐藏文件。容器禁网，变更立即生效。切换目录后需重新确认。",
                        )}
                      </small>
                    )}
                    {modeSaved && !busy && (
                      <small role="status">
                        {selectedMode === "local" && tool.shell_mode === "local"
                          ? !tool.enabled || tool.policy_blocked
                            ? t("本机启动测试通过，工具仍不可用。请检查工具状态和策略。")
                            : tool.allowed
                              ? t("本机启动测试通过，工具已放行。每条命令仍需审批。")
                              : t("本机启动测试通过。请点击「授权」并确认，之后每条命令仍需审批。")
                          : desktopMode
                            ? t("模式已保存，启动测试通过。")
                            : t("模式已保存，仍需满足工具授权和执行器要求。")}
                      </small>
                    )}
                  </>
                )}
                {tool.enabled &&
                  !tool.allowed &&
                  tool.reason &&
                  (!tool.shell_mode || !mode || mode === tool.shell_mode) && (
                    <small>
                      {tool.policy_blocked &&
                      tool.name === "shell.exec" &&
                      (!tool.shell_mode || tool.shell_mode === "isolated")
                        ? t(
                            "目录隔离已拦截命令执行。可信桌面项目可切换到本机受控执行。需要隔离时请配置禁网的 Docker 或 gVisor。预览网站请授权 workspace.preview.start。",
                          )
                        : tool.reason}
                    </small>
                  )}
              </div>
              <Inline size={8} className="studio-tool-tags" wrap>
                <Tag>{tool.execution_type}</Tag>
                {tool.shell_mode && mode && mode !== tool.shell_mode ? (
                  <Tag color="warning">{t("尚未保存")}</Tag>
                ) : (
                  <Tag color={!tool.enabled ? undefined : tool.allowed ? "success" : "warning"}>
                    {!tool.enabled ? t("已停用") : tool.allowed ? t("已放行") : t("未放行")}
                  </Tag>
                )}
                {writable &&
                  tool.enabled &&
                  !tool.policy_blocked &&
                  (!tool.shell_mode || !mode || mode === tool.shell_mode) && (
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
