import {Button, Card, Checkbox, downloadText, Input} from "@prism/ui";
import {useEffect, useState} from "react";
import {usePreferences} from "../../../preferences/Preferences";
import {useChat} from "../../../stores/chat";
import {useAuth} from "../../../stores/auth";
import {saveVersion} from "./evalLibrary";
import {saveRegression} from "./saveRegression";
import type {Run} from "../../../types";
import {buildEvalSuite, type EvalFields, sourcePrompt} from "./evalSuite";

export function EvalDraft({run}: {run: Run}) {
  const {t} = usePreferences();
  const me = useAuth((s) => s.me);
  const [result, mark] = useState("");
  async function add() {
    if (!me?.key_id || me.impersonator) return;
    mark("busy");
    const current = () => useAuth.getState().me?.key_id === me.key_id && !useAuth.getState().me?.impersonator;
    try {
      const prompt = await sourcePrompt(run, useChat.getState().interruptedReply, current);
      if (!current()) return;
      if (!prompt.trim()) {
        setActive(true);
        mark("");
        return;
      }
      mark(saveRegression(me.key_id, run.id, prompt));
    } catch {
      mark("error");
    }
  }
  const [active, setActive] = useState(false);
  if (run.status !== "failed") return null;
  return active ? (
    <DraftForm key={run.id} run={run} close={() => setActive(false)} />
  ) : (
    <div style={{display: "grid", gap: 8}}>
      {me?.key_id && !me.impersonator && me.permissions.includes("write:agents") && (
        <>
          <small>{t("尝试脱敏后保存到本机，默认断言运行成功。请在共享前复核敏感信息。")}</small>
          <Button disabled={!!result && result !== "error"} onClick={add}>
            {t("一键加入本机回归集")}
          </Button>
          {result === "saved" && <small role="status">{t("已加入评测中心的本机回归集。")}</small>}
          {result === "duplicate" && <small role="status">{t("该运行已在回归集中。")}</small>}
          {result === "error" && <small role="alert">{t("无法自动保存，请改用评测草稿。")}</small>}
        </>
      )}
      <Button disabled={result === "busy"} type="primary" onClick={() => setActive(true)}>
        {t("生成评测草稿")}
      </Button>
    </div>
  );
}

function DraftForm({run, close}: {run: Run; close: () => void}) {
  const me = useAuth((s) => s.me);
  const [saved, mark] = useState<"saved" | "error">();
  const {t} = usePreferences();
  const [fields, setFields] = useState<EvalFields>({
    name: t("失败回归用例"),
    prompt: "",
    include: "",
    exclude: "",
    calls: "",
    duration: "",
  });
  const [phase, setPhase] = useState<"loading" | "matched" | "manual">("loading");
  const [checked, confirm] = useState(false);
  useEffect(() => {
    let valid = true;
    sourcePrompt(run, useChat.getState().interruptedReply, () => valid)
      .catch(() => "")
      .then((prompt) => {
        if (!valid) return;
        setFields((f) => ({...f, prompt}));
        setPhase(prompt ? "matched" : "manual");
      });
    return () => {
      valid = false;
    };
  }, [run]);
  function change(key: keyof EvalFields, value: string) {
    mark(undefined);
    confirm(false);
    setFields((f) => ({...f, [key]: value}));
  }
  const suite = buildEvalSuite(fields);
  const preview = suite ? JSON.stringify(suite, null, 2) : "";
  const elapsed = Date.parse(run.finished_at ?? "") - Date.parse(run.started_at);
  const inputs: [keyof EvalFields, string, number][] = [
    ["name", t("用例名称"), 1],
    ["prompt", t("复现输入"), 4],
    ["include", t("回答必须包含，每行一项"), 2],
    ["exclude", t("回答不得包含，每行一项"), 2],
    ["calls", t("工具调用上限，可留空"), 1],
    ["duration", t("耗时上限（毫秒），可留空"), 1],
  ];
  return (
    <Card
      size="small"
      title={t("回归评测草稿")}
      extra={
        <Button size="small" onClick={close}>
          {t("丢弃草稿")}
        </Button>
      }
    >
      <div style={{display: "grid", gap: 10, minWidth: 0}}>
        <small>
          {t(
            "原运行 · 错误码 {0} · 工具调用 {1} 次 · 耗时 {2} ms",
            run.error_code ?? "—",
            run.tool_calls,
            elapsed >= 0 ? elapsed : "—",
          )}
        </small>
        <p role="status">
          {phase === "loading"
            ? t("正在匹配原始输入…")
            : phase === "matched"
              ? t("已匹配输入并尝试脱敏，请核对内容。")
              : t("未找到可安全关联的输入，请手动填写复现步骤。")}
        </p>
        {phase !== "loading" && (
          <>
            {inputs.map(([key, label, rows]) => (
              <div key={key}>
                <div>{label}</div>
                {rows === 1 ? (
                  <Input
                    aria-label={label}
                    value={fields[key]}
                    onChange={(e) => change(key, e.target.value)}
                  />
                ) : (
                  <Input.TextArea
                    aria-label={label}
                    rows={rows}
                    value={fields[key]}
                    onChange={(e) => change(key, e.target.value)}
                  />
                )}
              </div>
            ))}
            <small>{t("默认要求运行成功。建议补充业务断言，避免仅凭状态判定通过。")}</small>
            {!suite ? (
              <small role="alert">
                {t(
                  "请填写名称（最多 80 字）和输入（最多 30000 字）。断言不能冲突，次数须为非负整数，耗时须为正整数。",
                )}
              </small>
            ) : (
              <>
                <strong>{t("导出预览")}</strong>
                <pre
                  style={{whiteSpace: "pre-wrap", overflowWrap: "anywhere", maxHeight: 260, overflow: "auto"}}
                >
                  {preview}
                </pre>
                <small>
                  {t("仅下载 JSON，不执行任务或复制工具授权。后续运行评测会使用配置的模型，可能产生费用。")}
                </small>
                <Checkbox checked={checked} onChange={(e) => confirm(e.target.checked)}>
                  {t("已核对断言并移除敏感信息")}
                </Checkbox>
                <Button
                  type="primary"
                  disabled={!checked}
                  onClick={() => downloadText(preview, "regression.json", "application/json")}
                >
                  {t("下载评测套件")}
                </Button>
                {me?.key_id && !me.impersonator && (
                  <Button
                    disabled={!checked || saved === "saved"}
                    onClick={() => {
                      try {
                        saveVersion(me.key_id, preview);
                        mark("saved");
                      } catch {
                        mark("error");
                      }
                    }}
                  >
                    {t("保存到本机评测中心")}
                  </Button>
                )}
                {saved && (
                  <small role="status">
                    {saved === "saved"
                      ? t("已保存，可在运行监控的评测中心查看。")
                      : t("本机评测数据保存失败，请检查存储空间。")}
                  </small>
                )}
              </>
            )}
          </>
        )}
      </div>
    </Card>
  );
}
