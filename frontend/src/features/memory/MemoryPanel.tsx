import {Textarea} from "@prism/ui";
import {useCallback, useEffect, useState} from "react";
import {Save} from "lucide-react";
import {Button, Modal, Select} from "@prism/ui";
import {Card, Tabs} from "@prism/ui";
import type {TabItem} from "@prism/ui";
import {api} from "../../api";
import type {Agent, Me, Memory as MemoryRow} from "../../types";
import {MemoryAtlas} from "./MemoryAtlas";
import {MemoryList} from "./MemoryList";
import {MemoryLayers} from "./MemoryLayers";
import {MemoryMcpAccess} from "./MemoryMcpAccess";
import {MemoryPolicy} from "./MemoryPolicy";
import {MemoryReview} from "./MemoryReview";
import {MemoryTransfer} from "./MemoryTransfer";
import {usePreferences} from "../../preferences/Preferences";
import "./memory.css";

type Stats = {atoms: number; candidates: number; raw_events: number};

export function MemoryPanel({
  agents,
  me,
  onError,
  initialFocus,
}: {
  agents: Agent[];
  me: Me | null;
  onError: (err: unknown) => void;
  initialFocus: MemoryRow | null;
}) {
  const {t} = usePreferences();
  const canWrite = Boolean(me?.permissions.includes("write:agents"));
  const [tab, setTab] = useState("library");
  // 页面级范围：列表、待审、策略共用，避免每张卡片各选一次 Agent。
  const [scope, setScope] = useState("");
  const [stats, setStats] = useState<Stats | null>(null);
  const [dialog, setDialog] = useState<"create" | "transfer" | null>(null);
  const [content, setContent] = useState("");
  const [createScope, setCreateScope] = useState("");
  const [busy, setBusy] = useState(false);
  const [revision, setRevision] = useState(0);

  const loadStats = useCallback(
    async (agentId: string) => {
      try {
        setStats(await api.memoryStats(agentId || undefined));
      } catch (err) {
        onError(err);
      }
    },
    [onError],
  );

  useEffect(() => {
    void loadStats(scope);
  }, [scope, loadStats]);

  // 从搜索或 /memory 跳进来时，落回列表并高亮命中项。
  useEffect(() => {
    if (initialFocus) setTab("library");
  }, [initialFocus]);

  async function add() {
    if (!content.trim() || busy) return;
    setBusy(true);
    try {
      await api.createMemory({content: content.trim(), agent_id: createScope || undefined});
      setContent("");
      setDialog(null);
      setRevision((value) => value + 1);
      void loadStats(scope);
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  const tabs: TabItem[] = [
    {
      key: "library",
      label: t("记忆"),
      children: (
        <MemoryList
          agents={agents}
          canWrite={canWrite}
          scope={scope}
          reloadKey={revision}
          initialFocus={initialFocus}
          onError={onError}
          onChanged={() => void loadStats(scope)}
          onScope={setScope}
          onCreate={() => {
            setContent("");
            setCreateScope(scope);
            setDialog("create");
          }}
          onTransfer={() => setDialog("transfer")}
        />
      ),
    },
    {
      key: "atlas",
      label: t("记忆画布"),
      children:
        tab === "atlas" ? (
          <MemoryAtlas
            key={JSON.stringify([scope, canWrite])}
            agents={agents}
            scope={scope}
            canWrite={canWrite}
          />
        ) : null,
    },
  ];

  if (canWrite) {
    tabs.push({
      key: "review",
      label: (
        <>
          {t("待审")}{" "}
          {stats && stats.candidates > 0 && <span className="memory-tab-count">{stats.candidates}</span>}
        </>
      ),
      children:
        tab === "review" ? (
          <MemoryReview
            agents={agents}
            agentId={scope}
            onPickAgent={setScope}
            onError={onError}
            onChanged={() => void loadStats(scope)}
          />
        ) : null,
    });
  }

  tabs.push({
    key: "settings",
    label: t("策略与接入"),
    children:
      tab === "settings" ? (
        <div className="memory-settings">
          {canWrite && (
            <Card size="small" title={t("强记忆与审阅")}>
              <p className="muted">
                {t("用户资料与手工记忆是人工来源，优先级高于自动提炼；冲突时自动记忆会进入待审。")}
              </p>
              <MemoryPolicy agentId={scope} />
            </Card>
          )}
          {canWrite && (
            <Card size="small" title={t("情景与日志")}>
              <MemoryLayers agentId={scope} />
            </Card>
          )}
          <Card size="small" title={t("MCP 接入（多终端共享）")} className="memory-settings-wide">
            <MemoryMcpAccess />
          </Card>
        </div>
      ) : null,
  });

  return (
    <div className="workspace-page memory-page">
      <Tabs
        className="workspace-tabs memory-tabs"
        lazy
        activeKey={tab}
        onChange={setTab}
        tabBarExtraContent={
          <label className="memory-scope">
            <span>{t("范围")}</span>
            <Select
              label={t("范围")}
              value={scope}
              disabled={!agents.length}
              onChange={setScope}
              options={[
                {value: "", label: t("全部 Agent")},
                ...agents.map((agent) => ({value: agent.id, label: agent.name})),
              ]}
            />
          </label>
        }
        items={tabs}
      />
      <Modal
        footer={null}
        open={dialog === "create"}
        title={t("记一条")}
        closeLabel={t("关闭")}
        closeDisabled={busy}
        onOpenChange={(open) => {
          if (!open && !busy) setDialog(null);
        }}
      >
        <form
          className="ui-dialog-form"
          onSubmit={(event) => {
            event.preventDefault();
            void add();
          }}
        >
          <label>
            {t("内容")}
            <Textarea
              rows={4}
              value={content}
              className="ctl-input memory-content"
              placeholder={t("值得跨会话记住的事实，例如：项目统一使用深色主题")}
              onChange={(event) => setContent(event.target.value)}
              required
            />
          </label>
          <div className="memory-field">
            <span>{t("范围")}</span>
            <Select
              label={t("范围")}
              value={createScope}
              onChange={setCreateScope}
              options={[
                {value: "", label: t("租户级（所有 Agent 可见）")},
                ...agents.map((item) => ({value: item.id, label: item.name})),
              ]}
            />
          </div>
          <small className="muted">
            {t("运行时按词法相关度自动注入相关条目（最多 5 条）。这是关键词召回，不是语义检索。")}
          </small>
          <div className="ui-dialog-actions">
            <Button disabled={busy} onClick={() => setDialog(null)}>
              {t("取消")}
            </Button>
            <Button type="submit" variant="primary" disabled={busy || !content.trim()} loading={busy}>
              <Save className="workspace-tab-icon" aria-hidden="true" />
              {t("保存记忆")}
            </Button>
          </div>
        </form>
      </Modal>
      {canWrite && (
        <Modal
          footer={null}
          open={dialog === "transfer"}
          title={t("Agent 记忆迁移")}
          closeLabel={t("关闭")}
          onOpenChange={(open) => {
            if (!open) setDialog(null);
          }}
        >
          <MemoryTransfer
            agents={agents}
            onError={onError}
            onImported={() => {
              setRevision((value) => value + 1);
              void loadStats(scope);
            }}
          />
          <div className="ui-dialog-actions">
            <Button onClick={() => setDialog(null)}>{t("关闭")}</Button>
          </div>
        </Modal>
      )}
    </div>
  );
}
