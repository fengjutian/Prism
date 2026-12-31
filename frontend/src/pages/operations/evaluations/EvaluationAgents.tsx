import {Button, Card, Checkbox, Inline, Modal, Table, type TableColumnsType} from "@prism/ui";
import {useEffect, useState} from "react";
import {request} from "../../../client/transport";
import {usePreferences} from "../../../preferences/Preferences";
import type {Agent} from "../../../types";

export function EvaluationAgents({writable}: {writable: boolean}) {
  const [revision, refresh] = useState(0);
  return <AgentList key={revision} writable={writable} reload={() => refresh(revision + 1)} />;
}

function AgentList({writable, reload}: {writable: boolean; reload: () => void}) {
  const {t, language} = usePreferences();
  const [rows, setRows] = useState<Agent[]>([]);
  const [selection, select] = useState<string[]>([]);
  const [confirming, confirm] = useState(false);
  const [busy, setBusy] = useState(true);
  const [failed, setFailed] = useState(false);
  const [failures, setFailures] = useState(0);

  useEffect(() => {
    let active = true;
    async function load() {
      const records: Agent[] = [];
      let offset = 0;
      while (active) {
        const page = await request<{items: Agent[]; total: number}>(
          `/agents?eval_only=true&offset=${offset}&limit=200`,
        );
        records.push(...page.items.filter((row) => row.source === "eval"));
        offset += page.items.length;
        if (!page.items.length || offset >= page.total) break;
      }
      if (active) setRows(records);
    }
    setBusy(true);
    setFailed(false);
    select([]);
    load()
      .catch(() => {
        if (active) setFailed(true);
      })
      .finally(() => {
        if (active) setBusy(false);
      });
    return () => {
      active = false;
    };
  }, []);

  async function clean() {
    if (busy || !writable) return;
    confirm(false);
    setBusy(true);
    const remaining: string[] = [];
    for (const id of selection) {
      try {
        await request<void>(`/agents/${encodeURIComponent(id)}?eval_only=true`, {method: "DELETE"});
      } catch {
        remaining.push(id);
      }
    }
    setRows(rows.filter((row) => !selection.includes(row.id) || remaining.includes(row.id)));
    select(remaining);
    setFailures(remaining.length);
    setBusy(false);
  }

  const columns: TableColumnsType<Agent> = [
    {
      title: t("名称"),
      render: (_, row) =>
        writable ? (
          <Checkbox
            disabled={busy}
            checked={selection.includes(row.id)}
            onChange={(e) =>
              select(e.target.checked ? [...selection, row.id] : selection.filter((id) => id !== row.id))
            }
          >
            {row.name}
          </Checkbox>
        ) : (
          row.name
        ),
    },
    {title: t("模型"), dataIndex: "model"},
    {title: t("更新时间"), render: (_, row) => new Date(row.updated_at).toLocaleString(language)},
  ];
  return (
    <Card title={t("评测 Agent")}>
      <p>{t("这里只显示当前工作区保留的评测 Agent。临时库中的评测不会出现在这里。")}</p>
      <Inline>
        <Button
          disabled={busy}
          onClick={() => {
            reload();
          }}
        >
          {t("刷新")}
        </Button>
        {writable && rows.length > 0 && !failed && (
          <>
            <Checkbox
              disabled={busy}
              checked={selection.length === rows.length}
              onChange={(e) => select(e.target.checked ? rows.map((row) => row.id) : [])}
            >
              {t("选择全部 {0} 条", rows.length)}
            </Checkbox>
            <Button disabled={busy || !selection.length} onClick={() => confirm(true)}>
              {t("清理所选 ({0})", selection.length)}
            </Button>
          </>
        )}
      </Inline>
      {failures > 0 && <p role="alert">{t("有 {0} 条未能清理，已保留选择。", failures)}</p>}
      {busy && <p role="status">{t("正在处理评测 Agent…")}</p>}
      {failed ? (
        <p role="alert">{t("无法加载评测 Agent，请刷新重试。")}</p>
      ) : rows.length ? (
        <Table size="small" rowKey="id" columns={columns} dataSource={rows} aria-label={t("评测 Agent")} />
      ) : (
        !busy && <p>{t("暂无历史评测 Agent。")}</p>
      )}
      <Modal
        open={confirming}
        title={t("确认删除 {0} 个评测 Agent？", selection.length)}
        okText={t("确认删除")}
        cancelText={t("取消")}
        onCancel={() => confirm(false)}
        onOk={clean}
      >
        <p>{t("历史来源由旧名称推断，请核对所选记录。关联会话和产物也会删除，操作无法撤销。")}</p>
        <ul>
          {rows
            .filter((row) => selection.includes(row.id))
            .map((row) => (
              <li key={row.id}>
                {row.name} · {row.model} · {new Date(row.updated_at).toLocaleString(language)}
              </li>
            ))}
        </ul>
      </Modal>
    </Card>
  );
}
