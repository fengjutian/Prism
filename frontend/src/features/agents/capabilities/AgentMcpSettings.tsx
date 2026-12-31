import {useEffect, useState} from "react";
import {request} from "../../../api";
import {getApiBase} from "../../../client/config";
import {usePreferences} from "../../../preferences/Preferences";
import {Button, Card, Checkbox, FormItem, Input, Spin} from "@prism/ui";

type Publication = {enabled: boolean};
type TestReply = {assistant_message?: {content: string}; approval_id?: string};

export function AgentMcpSettings({agentId}: {agentId: string}) {
  const {t} = usePreferences();
  const [publication, setPublication] = useState<Publication>();
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [prompt, setPrompt] = useState("");
  const [result, setResult] = useState("");
  const [error, setError] = useState("");
  const path = `/agents/${agentId}/mcp`;
  const url = new URL(`${getApiBase()}/mcp/agents`, window.location.origin).href;
  useEffect(() => {
    let active = true;
    request<Publication>(path)
      .then((value) => {
        if (active) setPublication(value);
      })
      .catch((error) => {
        if (active) setError(String(error));
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [path]);
  async function submit(enabled?: boolean) {
    setBusy(true);
    setError("");
    setResult("");
    try {
      if (enabled !== undefined) {
        setPublication(await request<Publication>(path, {method: "PUT", body: JSON.stringify({enabled})}));
      } else {
        const reply = await request<TestReply>(`${path}/test`, {
          method: "POST",
          body: JSON.stringify({content: prompt}),
        });
        setResult(reply.assistant_message?.content ?? t("等待审批"));
      }
    } catch (error) {
      setError(String(error));
    } finally {
      setBusy(false);
    }
  }
  return (
    <Card title="MCP" size="small">
      {loading && (
        <p role="status" className="muted">
          <Spin size="small" /> {t("加载中…")}
        </p>
      )}
      <Checkbox
        checked={publication?.enabled ?? false}
        disabled={!publication || busy}
        onChange={(event) => void submit(event.target.checked)}
      >
        {t("发布为 MCP 工具")}
      </Checkbox>
      {publication?.enabled && (
        <>
          <FormItem label={t("连接地址")}>
            <Input readOnly value={url} />
          </FormItem>
          <FormItem label={t("工具名称")}>
            <Input readOnly value={`agent_${agentId}`} />
          </FormItem>
          <p>Streamable HTTP · Authorization: Bearer &lt;API Key&gt;</p>
          <Button
            onClick={() =>
              void navigator.clipboard
                .writeText(
                  JSON.stringify(
                    {
                      url,
                      headers: {Authorization: "Bearer <API Key>"},
                    },
                    null,
                    2,
                  ),
                )
                .then(() => setResult(t("已复制连接配置")))
                .catch((error) => setError(String(error)))
            }
          >
            {t("复制连接配置")}
          </Button>
          <FormItem label={t("测试提示词")}>
            <Input value={prompt} onChange={(event) => setPrompt(event.target.value)} />
          </FormItem>
          <Button disabled={busy || !prompt.trim()} loading={busy} onClick={() => void submit()}>
            {t("测试调用（Ask 模式）")}
          </Button>
        </>
      )}
      {result && (
        <pre style={{whiteSpace: "pre-wrap"}} aria-live="polite">
          {result}
        </pre>
      )}
      {error && <p role="alert">{error}</p>}
    </Card>
  );
}
