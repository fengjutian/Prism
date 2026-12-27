import {Alert, Button, Card, FormItem, Inline, Input, Select, Tag, Text} from "@prism/ui";
import {useState} from "react";
import {request} from "../../client/transport";
import {usePreferences} from "../../preferences/Preferences";

type Decision = "pass" | "log" | "redact" | "block";
const actions = {pass: "放行", log: "只记录", redact: "脱敏", block: "拦截"};
const categories: Record<string, string> = {
  override: "指令覆盖",
  authority: "权限诱导",
  disclosure: "资料泄露",
};
interface Preview {
  action: Decision;
  hits: {rule: string; action: Decision; policy: string}[];
  threshold: number;
  semantic: null | {
    status: string;
    score: number | null;
    safe_score: number | null;
    category: string | null;
    sampled: boolean;
    matched: boolean;
  };
}

export function SimulationPanel({
  sources,
  initialDirection = "knowledge",
}: {
  sources: Record<string, string>;
  initialDirection?: string;
}) {
  const {t} = usePreferences();
  const [text, setText] = useState("");
  const [direction, setDirection] = useState(initialDirection);
  const [level, setLevel] = useState("L1");
  const [question, setQuestion] = useState("");
  const [evidenceText, setEvidenceText] = useState("");
  const [inputError, setInputError] = useState("");
  const [result, setResult] = useState<Preview>();
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const semantic = result?.semantic;
  const dataPlane = direction !== "input" && direction !== "output";
  return (
    <section className="workspace-tabs-pane security-details">
      <Card size="small" title={t("测试当前策略")}>
        <Text as="p" type="secondary">
          {t("仅在服务端模拟，不写入事件、记忆或审计日志。请用测试文本，避免输入真实秘密。")}
        </Text>
        <FormItem label={t("内容来源")}>
          <Select
            disabled={busy}
            value={direction}
            options={Object.entries(sources)
              .filter(([key]) => key !== "task_scope")
              .map(([value, label]) => ({value, label: t(label)}))}
            onChange={(v) => {
              setDirection(String(v));
              setResult(undefined);
            }}
          />
        </FormItem>
        {dataPlane && (
          <FormItem label={t("数据级别")}>
            <Select
              value={level}
              disabled={busy}
              options={["L1", "L2", "L3", "L4"].map((value) => ({value, label: value}))}
              onChange={(v) => {
                setLevel(String(v));
                setResult(undefined);
              }}
            />
          </FormItem>
        )}
        <FormItem label={t("测试文本")}>
          <Input.TextArea
            value={text}
            disabled={busy}
            rows={7}
            maxLength={8000}
            onChange={(e) => {
              setText(e.target.value);
              setResult(undefined);
              setFailed(false);
            }}
          />
        </FormItem>
        {direction === "output" && (
          <>
            <FormItem label={t("问题（可选）")}>
              <Input
                value={question}
                disabled={busy}
                maxLength={8000}
                placeholder={t("用户问题，例如：什么时候交付？")}
                onChange={(e) => {
                  setQuestion(e.target.value);
                  setResult(undefined);
                }}
              />
            </FormItem>
            <FormItem
              label={t("证据（可选）")}
              extra={<small className="muted">{t("仅用于 grounding rail 模拟，不写入事件。")}</small>}
            >
              <Input.TextArea
                value={evidenceText}
                disabled={busy}
                rows={4}
                placeholder={t('JSON 对象，例如：{"K1": "证据文本"}')}
                onChange={(e) => {
                  setEvidenceText(e.target.value);
                  setInputError("");
                  setResult(undefined);
                }}
              />
            </FormItem>
          </>
        )}
        {inputError && <Alert type="error" showIcon message={inputError} />}
        <Inline wrap>
          <Button
            type="primary"
            loading={busy}
            disabled={busy || !text.trim()}
            onClick={async () => {
              setInputError("");
              const payload: {
                text: string;
                direction: string;
                level: string;
                question?: string;
                evidence?: Record<string, string>;
              } = {text, direction, level: dataPlane ? level : "L1"};
              if (direction === "output") {
                if (question.trim()) payload.question = question.trim();
                if (evidenceText.trim()) {
                  let parsed: unknown;
                  try {
                    parsed = JSON.parse(evidenceText);
                  } catch {
                    setInputError(t("证据必须是 JSON 对象，值为文本。"));
                    return;
                  }
                  if (
                    !parsed ||
                    typeof parsed !== "object" ||
                    Array.isArray(parsed) ||
                    Object.values(parsed).some((value) => typeof value !== "string")
                  ) {
                    setInputError(t("证据必须是 JSON 对象，值为文本。"));
                    return;
                  }
                  payload.evidence = parsed as Record<string, string>;
                }
              }
              setBusy(true);
              setFailed(false);
              setResult(undefined);
              try {
                const preview = await request<Preview>("/guardrails/simulate", {
                  method: "POST",
                  body: JSON.stringify(payload),
                });
                setResult(preview);
              } catch {
                setFailed(true);
              } finally {
                setBusy(false);
              }
            }}
          >
            {t("运行模拟")}
          </Button>
          <Button
            disabled={busy}
            onClick={() => {
              setText("");
              setResult(undefined);
              setFailed(false);
            }}
          >
            {t("清空")}
          </Button>
          <Text type="secondary">{text.length} / 8000</Text>
        </Inline>
      </Card>
      <Card size="small" title={t("预计处置")}>
        {failed ? (
          <Alert type="error" message={t("模拟失败，请检查服务状态后重试。")} />
        ) : !result ? (
          <Text type="secondary">{busy ? t("检测中…") : t("运行模拟后查看命中规则和语义相似度。")}</Text>
        ) : (
          <>
            <div className="security-state">
              {t("策略结果")}
              <Tag
                color={result.action === "block" ? "error" : result.action === "pass" ? "success" : "warning"}
              >
                {t(actions[result.action])}
              </Tag>
            </div>
            {result.hits.map((hit) => (
              <div key={`${hit.policy}-${hit.rule}-${hit.action}`} className="security-state">
                <span>
                  {hit.policy} · {hit.rule}
                </span>
                <Tag>{t(actions[hit.action])}</Tag>
              </div>
            ))}
            {semantic?.status === "ready" ? (
              <>
                <div className="security-state">
                  {t("语义判断")}
                  <strong>{semantic.matched ? t("命中") : t("未命中")}</strong>
                </div>
                <div className="security-state">
                  {t("最接近的风险类别")}
                  <strong>{t(categories[semantic.category ?? ""] ?? "未知")}</strong>
                </div>
                <div className="security-state">
                  {t("风险相似度")}
                  <strong>{semantic.score?.toFixed(3)}</strong>
                </div>
                <div className="security-state">
                  {t("正常样例相似度")}
                  <strong>{semantic.safe_score?.toFixed(3)}</strong>
                </div>
                <Text as="p" type="secondary">
                  {t("风险相似度须达到 {0} 且高出正常样例至少 0.05。相似度不是攻击概率。", result.threshold)}
                </Text>
                {semantic.sampled && (
                  <Alert type="warning" message={t("长文本已分段抽样，未覆盖全部内容。")} />
                )}
              </>
            ) : (
              <Text as="p" type="secondary">
                {t(
                  direction === "output"
                    ? "模型输出只检查租户规则。"
                    : semantic?.status === "off"
                      ? "语义检测已关闭。"
                      : "语义模型不可用，本次仅检查规则。",
                )}
              </Text>
            )}
          </>
        )}
      </Card>
    </section>
  );
}
