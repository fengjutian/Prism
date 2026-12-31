import {Button, Card, Input, Select, Tag} from "@prism/ui";
import {useState} from "react";
import {request} from "../../../api";
import {usePreferences} from "../../../preferences/Preferences";
import {useAuth} from "../../../stores/auth";

type Effect = {id: string; tool: string; status: string; review: string | null};

export function EffectReview({runId}: {runId: string}) {
  const {t} = usePreferences();
  const me = useAuth((s) => s.me);
  const [items, setItems] = useState<Effect[]>();
  const [busy, setBusy] = useState(false);
  const [error, warn] = useState(false);
  const path = "/runs/" + encodeURIComponent(runId) + "/effects";
  if (!me?.key_id || me.impersonator || !me.permissions.includes("write:agents")) return null;
  async function load() {
    setBusy(true);
    warn(false);
    try {
      setItems(await request<Effect[]>(path));
    } catch {
      warn(true);
    } finally {
      setBusy(false);
    }
  }
  return (
    <Card
      size="small"
      className="obs-effect-review"
      title={t("外部操作核验")}
      extra={
        <Button size="small" loading={busy} disabled={busy} onClick={load}>
          {t("查看待核验调用")}
        </Button>
      }
    >
      {error && <p role="alert">{t("无法读取核验记录，请检查权限和运行状态。")}</p>}
      {items?.length === 0 && <small>{t("本次运行没有待核验记录。")}</small>}
      {items?.map((item) => (
        <ReviewRow key={item.id} item={item} path={path + "/" + encodeURIComponent(item.id)} />
      ))}
    </Card>
  );
}

function ReviewRow({item, path}: {item: Effect; path: string}) {
  const {t} = usePreferences();
  const [evidence, setEvidence] = useState("");
  const [busy, setBusy] = useState(false);
  const [note, edit] = useState("");
  const [decision, choose] = useState("");
  const [review, save] = useState(item.review);
  const [error, warn] = useState(false);
  const reasons: Record<string, string> = {
    unknown: t("结果未知，请在外部系统核实。"),
    succeeded: t("供应商报告成功"),
    failed: t("供应商报告失败"),
    running: t("供应商仍在执行"),
    queued: t("供应商任务排队中"),
    artifact: t("找到关联产物，仍需核实外部结果。"),
    file_matches: t("文件内容与写入记录一致"),
  };
  async function act(probe: boolean) {
    setBusy(true);
    warn(false);
    try {
      if (probe) setEvidence((await request<{evidence: string}>(path + "/probe", {method: "POST"})).evidence);
      else
        save(
          (
            await request<{review: string}>(path + "/review", {
              method: "POST",
              body: JSON.stringify({verdict: decision, evidence: note.trim()}),
            })
          ).review,
        );
    } catch {
      warn(true);
    } finally {
      setBusy(false);
    }
  }
  const verdict = review ?? item.review;
  return (
    <section style={{display: "grid", gap: 8, marginBlock: 12, overflowWrap: "anywhere"}}>
      <strong>
        {item.tool} · {item.id}
      </strong>
      {verdict ? (
        <Tag>{verdict === "applied" ? t("已确认生效") : t("已确认未生效")}</Tag>
      ) : (
        <>
          <Button disabled={busy} onClick={() => act(true)}>
            {t("只读核验")}
          </Button>
          {evidence && (
            <>
              <small role="status">{reasons[evidence] ?? reasons.unknown}</small>
              <Select
                aria-label={t("人工核验结论")}
                value={decision || undefined}
                placeholder={t("人工核验结论")}
                disabled={busy}
                onChange={(v) => choose(String(v))}
                options={[
                  {value: "applied", label: t("已确认生效")},
                  {value: "not_applied", label: t("已确认未生效")},
                ]}
              />
              <Input
                aria-label={t("核验依据")}
                placeholder={t("填写外部单号等依据，勿填密钥")}
                value={note}
                maxLength={160}
                disabled={busy}
                onChange={(e) => edit(e.target.value)}
              />
              <small>{t("提交后结论写入审计记录，不能修改，不会重发工具调用。")}</small>
              <Button
                disabled={busy || !note.trim() || !decision || ["queued", "running"].includes(evidence)}
                onClick={() => act(false)}
              >
                {t("确认并记录")}
              </Button>
            </>
          )}
        </>
      )}
      {error && <small role="alert">{t("核验失败或已有结论，请刷新记录。")}</small>}
    </section>
  );
}
