import {Button, Checkbox, Input, Select, Text} from "@prism/ui";
import {useState} from "react";
import {api} from "../../api";
import {usePreferences} from "../../preferences/Preferences";

const DEFAULT_SCHEMA = `{
  "type": "object",
  "properties": {
    "text": { "type": "string" }
  },
  "required": ["text"],
  "additionalProperties": false
}`;

const EXECUTOR_SCHEMA = `{
  "type": "object",
  "properties": {
    "command": { "type": "string" }
  },
  "required": ["command"],
  "additionalProperties": false
}`;

export function ToolRegistrationForm({
  canWriteTools,
  busy,
  setBusy,
  onError,
  onRegistered,
}: {
  canWriteTools: boolean;
  busy: boolean;
  setBusy: (value: boolean) => void;
  onError: (error: unknown) => void;
  onRegistered: () => Promise<void>;
}) {
  const {t} = usePreferences();
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [schema, setSchema] = useState(DEFAULT_SCHEMA);
  const [outputSchema, setOutputSchema] = useState("");
  const [executionType, setExecutionType] = useState<"builtin" | "executor">("builtin");
  const [runtime, setRuntime] = useState<"shell" | "python">("shell");
  const [image, setImage] = useState("");
  const [needsApproval, setNeedsApproval] = useState(false);

  function changeType(next: "builtin" | "executor") {
    setExecutionType(next);
    setSchema(next === "executor" ? EXECUTOR_SCHEMA : DEFAULT_SCHEMA);
  }

  async function register() {
    if (!canWriteTools || busy || !name.trim()) return;
    let parsed: Record<string, unknown>;
    try {
      parsed = JSON.parse(schema) as Record<string, unknown>;
    } catch {
      onError(new Error(t("input_schema 不是合法 JSON")));
      return;
    }
    let parsedOutput: Record<string, unknown> | undefined;
    if (outputSchema.trim()) {
      try {
        parsedOutput = JSON.parse(outputSchema) as Record<string, unknown>;
      } catch {
        onError(new Error(t("output_schema 不是合法 JSON")));
        return;
      }
    }

    setBusy(true);
    try {
      const payload: Parameters<typeof api.createTool>[0] = {
        name: name.trim(),
        description: description.trim(),
        input_schema: parsed,
        execution_type: executionType,
        requires_approval: needsApproval,
      };
      if (parsedOutput) payload.output_schema = parsedOutput;
      if (executionType === "executor")
        payload.config = {runtime, ...(image.trim() ? {image: image.trim()} : {})};
      await api.createTool(payload);
      setName("");
      setDescription("");
      setOutputSchema("");
      await onRegistered();
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="workspace-tabs-pane">
      {canWriteTools ? (
        <div className="stack">
          <Input
            value={name}
            onChange={(event) => setName(event.target.value)}
            placeholder={t("工具名，例如 echo")}
            aria-label={t("工具名")}
          />
          <Input
            value={description}
            onChange={(event) => setDescription(event.target.value)}
            placeholder={t("描述")}
            aria-label={t("描述")}
          />
          <label className="muted" htmlFor="tool-type">
            {t("类型")}
          </label>
          <Select
            id="tool-type"
            value={executionType}
            style={{width: "100%"}}
            onChange={(value) => changeType(value as "builtin" | "executor")}
            options={[
              {value: "builtin", label: t("builtin（内建实现）")},
              {value: "executor", label: t("executor（Docker 隔离执行）")},
            ]}
          />
          {executionType === "executor" && (
            <>
              <label className="muted" htmlFor="tool-runtime">
                {t("运行时")}
              </label>
              <Select
                id="tool-runtime"
                value={runtime}
                style={{width: "100%"}}
                onChange={(value) => setRuntime(value as "shell" | "python")}
                options={[
                  {value: "shell", label: "shell"},
                  {value: "python", label: "python"},
                ]}
              />
              <Input
                value={image}
                onChange={(event) => setImage(event.target.value)}
                placeholder={t("镜像（可选，默认 python:3.12-slim）")}
              />
            </>
          )}
          <Input.TextArea
            rows={9}
            spellCheck={false}
            value={schema}
            className="mono"
            onChange={(event) => setSchema(event.target.value)}
          />
          <Input.TextArea
            rows={5}
            spellCheck={false}
            value={outputSchema}
            className="mono"
            placeholder={t("返回值 JSON Schema（可选）")}
            aria-label={t("返回值 JSON Schema（可选）")}
            onChange={(event) => setOutputSchema(event.target.value)}
          />
          <small className="muted">
            {executionType === "executor"
              ? t("命令由模型调用时给出，仍需策略放行；服务端要启用 EXECUTOR_ENABLED。")
              : t("内建实现只有 echo 与 current_time；注册其它名字不会获得执行能力。")}
          </small>
          <Checkbox checked={needsApproval} onChange={(event) => setNeedsApproval(event.target.checked)}>
            {t("执行前需要人工审批")}
          </Checkbox>
          <Button type="primary" disabled={busy || !name.trim()} onClick={() => void register()}>
            {t("注册工具")}
          </Button>
        </div>
      ) : (
        <Text type="secondary">{t("当前角色只读，注册工具需要 admin。")}</Text>
      )}
    </div>
  );
}
