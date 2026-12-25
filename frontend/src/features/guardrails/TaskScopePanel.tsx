import {Alert, Button, Card, FormItem, Inline, Input, Select, Spin, Text} from "@prism/ui";
import {useEffect, useState} from "react";
import {request} from "../../client/transport";
import {usePreferences} from "../../preferences/Preferences";
import type {Page} from "../../types";

type Props = {canEdit: boolean; onError: (error: unknown) => void};
type Controls = {task_scope: Record<string, Record<string, unknown>> | null};
type Choice = {id: string; name?: string; title?: string};

function ScopePicker({
  path,
  label,
  value,
  change,
  onError,
}: {
  path: string;
  label: string;
  value?: string;
  change: (id: string) => void;
  onError: Props["onError"];
}) {
  const {t} = usePreferences();
  const [offset, setOffset] = useState(0);
  const [page, setPage] = useState<Page<Choice>>();
  const [loading, setLoading] = useState(true);
  useEffect(() => {
    let current = true;
    setPage(undefined);
    setLoading(true);
    void request<Page<Choice>>(`${path}?offset=${offset}&limit=50`).then(
      (result) => {
        if (current) {
          setPage(result);
          setLoading(false);
        }
      },
      (error) => {
        if (current) {
          setLoading(false);
          onError(error);
        }
      },
    );
    return () => {
      current = false;
    };
  }, [path, offset, onError]);
  return (
    <FormItem label={label}>
      <Select
        value={value}
        placeholder={label}
        disabled={!page?.items.length}
        onChange={(id) => change(String(id))}
        options={(page?.items ?? []).map((item) => ({
          value: item.id,
          label: `${item.name || item.title || label} · ${item.id.slice(-8)}`,
        }))}
      />
      {loading && (
        <p role="status" className="muted">
          <Spin size="small" /> {t("加载中…")}
        </p>
      )}
      {page && page.total === 0 && <Text type="secondary">{t("暂无可选项")}</Text>}
      {page && page.total > page.limit && (
        <Inline>
          <Button
            size="small"
            disabled={!offset}
            onClick={() => {
              change("");
              setOffset(offset - page.limit);
            }}
          >
            {t("上一页")}
          </Button>
          <Button
            size="small"
            disabled={offset + page.limit >= page.total}
            onClick={() => {
              change("");
              setOffset(offset + page.limit);
            }}
          >
            {t("下一页")}
          </Button>
        </Inline>
      )}
    </FormItem>
  );
}

export function ScopeEditor({id, canEdit, onError}: Props & {id: string}) {
  const {t} = usePreferences();
  const path = `/conversations/${encodeURIComponent(id)}/controls`;
  const [initial, setInitial] = useState<string>();
  const [draft, setDraft] = useState("");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  useEffect(() => {
    let current = true;
    void request<Controls>(path).then(
      (data) => {
        if (!current) return;
        const text = JSON.stringify(data.task_scope ?? null, null, 2);
        setInitial(text);
        setDraft(text);
        setLoading(false);
      },
      (err) => {
        if (current) {
          setLoading(false);
          onError(err);
        }
      },
    );
    return () => {
      current = false;
    };
  }, [path, onError]);
  async function saveScope() {
    setError("");
    setNote("");
    let scope: unknown;
    try {
      scope = JSON.parse(draft);
      if (
        scope !== null &&
        (typeof scope !== "object" ||
          Array.isArray(scope) ||
          Object.entries(scope).some(
            ([key, v]) => !key.trim() || !v || typeof v !== "object" || Array.isArray(v),
          ))
      ) {
        throw new Error();
      }
    } catch {
      setError(t("请填写工具名与参数对象组成的 JSON，或填写 null。"));
      return;
    }
    setBusy(true);
    try {
      const latest = await request<Controls>(path);
      if (JSON.stringify(latest.task_scope ?? null, null, 2) !== initial) {
        setError(t("授权已被其他人修改，请重新选择会话后再编辑。"));
        return;
      }
      const saved = await request<Controls>(path, {
        method: "PUT",
        body: JSON.stringify({...latest, task_scope: scope}),
      });
      const text = JSON.stringify(saved.task_scope, null, 2);
      setInitial(text);
      setDraft(text);
      setNote(t("已保存，从下次运行生效。"));
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <FormItem label={t("允许的工具与固定参数")}>
        {loading && (
          <p role="status" className="muted">
            <Spin size="small" /> {t("加载中…")}
          </p>
        )}
        <Input.TextArea
          rows={7}
          value={draft}
          readOnly={!canEdit || busy || initial === undefined}
          onChange={(e) => {
            setDraft(e.target.value);
            setNote("");
            setError("");
          }}
        />
      </FormItem>
      <Text as="p" type="secondary">
        {t(
          "null 沿用原权限，{} 禁止全部工具。指定工具时，只允许列出的工具，固定参数必须完全匹配。请勿填写密钥。",
        )}
      </Text>
      <Text code>{'{"echo": {"text": "hello"}}'}</Text>
      {error && <Alert type="error" message={error} />}
      {note && <Alert type="success" message={note} />}
      {canEdit && (
        <div style={{marginTop: 16}}>
          <Button
            type="primary"
            disabled={initial === undefined || initial === draft || busy}
            onClick={() => void saveScope()}
          >
            {t("保存授权")}
          </Button>
        </div>
      )}
    </>
  );
}

export function TaskScopePanel({canEdit, onError}: Props) {
  const {t} = usePreferences();
  const [agent, setAgent] = useState("");
  const [chat, setChat] = useState("");
  return (
    <div className="workspace-tabs-pane">
      <Card size="small" title={t("会话工具授权")}>
        {!canEdit && <Alert type="info" message={t("编辑授权需要 write:agents 权限。")} />}
        <ScopePicker
          path="/agents"
          label={t("选择 Agent")}
          value={agent || undefined}
          change={(id) => {
            setAgent(id);
            setChat("");
          }}
          onError={onError}
        />
        {agent && (
          <ScopePicker
            key={agent}
            path={`/agents/${encodeURIComponent(agent)}/conversations`}
            label={t("选择会话")}
            value={chat || undefined}
            change={setChat}
            onError={onError}
          />
        )}
        {chat && <ScopeEditor key={chat} id={chat} canEdit={canEdit} onError={onError} />}
      </Card>
    </div>
  );
}
