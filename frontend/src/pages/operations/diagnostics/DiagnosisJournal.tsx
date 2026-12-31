import {Button, Disclosure, DisclosureSummary, Input, Modal, Tag} from "@prism/ui";
import {createContext, type ReactNode, useContext, useState} from "react";
import {usePreferences} from "../../../preferences/Preferences";
import {useAuth} from "../../../stores/auth";
import {type Issue, issueId, readIssues, type Signal, type Step, verifySignal} from "./diagnosisReview";

const Journal = createContext<((signal: Signal) => ReactNode) | null>(null);
export function ReviewButton({signal}: {signal: Signal}) {
  const render = useContext(Journal);
  return render?.(signal) ?? null;
}

export function DiagnosisJournal({children}: {children: ReactNode}) {
  const me = useAuth((s) => s.me);
  if (!me?.key_id || me.impersonator || !me.permissions.includes("read")) return <>{children}</>;
  return (
    <LocalJournal key={me.key_id} owner={me.key_id} quality={me.permissions.includes("write:agents")}>
      {children}
    </LocalJournal>
  );
}

function LocalJournal({owner, quality, children}: {owner: string; quality: boolean; children: ReactNode}) {
  const {t, language} = usePreferences();
  const key = `prism:diagnoses:v1:${encodeURIComponent(owner)}`;
  const [store, setStore] = useState(() => {
    try {
      const raw = localStorage.getItem(key);
      return {raw, items: readIssues(raw)};
    } catch {
      return null;
    }
  });
  const [active, select] = useState<Signal>();
  const [note, write] = useState("");
  const [busy, wait] = useState(false);
  const [error, warn] = useState("");
  const [deleting, remove] = useState(false);
  if (!store)
    return (
      <>
        <small role="alert">{t("本机诊断记录不可读，已暂停写入。")}</small>
        {children}
      </>
    );
  const {raw, items} = store;
  const visible = items.filter((i) => quality || i.signal.kind !== "quality");
  const titles = {
    cost: t("单次成本上升"),
    tool: t("工具重复失败"),
    duration: t("运行耗时偏高"),
    input: t("输入 Token 偏高"),
    quality: t("评测退化"),
  };
  const labels = {
    confirmed: t("已确认"),
    fixed: t("待验证"),
    ignored: t("已忽略"),
    verified: t("验证通过"),
    unchanged: t("验证未通过"),
  };
  const find = (s: Signal) => visible.find((i) => issueId(i.signal) === issueId(s));
  const current = active && find(active);
  const status = current?.history[0].status;
  function show(signal?: Signal) {
    select(signal);
    write("");
    warn("");
    remove(false);
  }
  function persist(step?: Step) {
    if (!active) return;
    try {
      const me = useAuth.getState().me;
      if (me?.key_id !== owner || me.impersonator || localStorage.getItem(key) !== raw)
        throw new Error("conflict");
      const next: Issue[] = items.filter((i) => issueId(i.signal) !== issueId(active));
      if (step) next.unshift({signal: active, history: [step, ...(current?.history ?? [])]});
      const json = JSON.stringify(next);
      localStorage.setItem(key, json);
      setStore({raw: json, items: next});
      show(step?.evidence ? active : undefined);
    } catch {
      warn(t("保存失败，请检查浏览器存储或刷新页面后重试。"));
    }
  }
  async function verify() {
    const fixed = current?.history.find((h) => h.status === "fixed");
    if (!active || !fixed || busy) return;
    wait(true);
    warn("");
    try {
      const evidence = await verifySignal(active, fixed.at);
      if (!evidence) {
        warn(t("尚无足够的修复后可比样本，请稍后再验证。"));
        return;
      }
      const passed = active.kind === "quality" ? evidence.after === 0 : evidence.after < active.before;
      persist({status: passed ? "verified" : "unchanged", at: Date.now(), note: note.trim(), evidence});
    } catch {
      warn(t("验证数据读取失败，未更改处理状态。"));
    } finally {
      wait(false);
    }
  }
  const format = (s: Signal, n: number) =>
    `${n.toLocaleString(language, {maximumSignificantDigits: 6})} ${s.kind === "cost" ? s.currency : s.kind === "tool" ? "%" : s.kind === "duration" ? "ms" : s.kind === "input" ? "Token" : t("项")}`;
  const render = (signal: Signal) => {
    const saved = find(signal);
    return (
      <Button size="small" onClick={() => show(saved?.signal ?? signal)}>
        {saved ? labels[saved.history[0].status] : t("处理诊断")}
      </Button>
    );
  };
  const pending = visible.filter((i) => !["verified", "ignored"].includes(i.history[0].status)).length;
  return (
    <Journal.Provider value={render}>
      {visible.length > 0 && (
        <Disclosure>
          <DisclosureSummary>
            {t("本机诊断台账 · 待处理 {0} / {1}", pending, visible.length)}
          </DisclosureSummary>
          {visible.map(({signal: s, history}) => (
            <div key={issueId(s)} className="obs-head" style={{overflowWrap: "anywhere"}}>
              <span>
                {titles[s.kind]} · {s.source} · {new Date(history[0].at).toLocaleString(language)}
              </span>
              {render(s)}
            </div>
          ))}
        </Disclosure>
      )}
      {children}
      {active && (
        <Modal
          open
          title={titles[active.kind]}
          footer={null}
          onCancel={() => {
            if (!busy) show();
          }}
        >
          <div style={{overflowWrap: "anywhere"}}>
            <p>
              {active.source}{" "}
              {active.kind === "tool" && [active.service, active.tool].filter(Boolean).join(" / ")}
            </p>
            <strong>{t("原始指标 {0}", format(active, active.before))}</strong>
            <p>
              {active.kind === "cost"
                ? t("比较修复后完整 UTC 日的同币种单次均价，下降即通过。")
                : active.kind === "quality"
                  ? t("最新完整批次中，原新增失败项全部恢复才通过。")
                  : active.kind === "tool"
                    ? t("同 Agent、模型和工具至少三次调用，失败率下降即通过。")
                    : t("同 Agent 和模型最近三次成功运行的中位数下降即通过。")}
            </p>
            {current?.history.map((h) => (
              <div key={h.at}>
                <Tag color={h.status === "verified" ? "green" : "blue"}>{labels[h.status]}</Tag>{" "}
                {new Date(h.at).toLocaleString(language)}
                {h.evidence && (
                  <div>
                    <b>
                      {format(active, active.before)} → {format(active, h.evidence.after)}
                    </b>
                    <p>
                      {t("样本量 {0}", h.evidence.count)} · {h.evidence.refs.join(", ")}
                    </p>
                  </div>
                )}
                <p>{h.note}</p>
              </div>
            ))}
            <p>{t("备注仅保存在本机，请勿填写密钥或敏感内容。")}</p>
            <Input.TextArea
              aria-label={t("处理备注")}
              rows={3}
              maxLength={500}
              disabled={busy}
              value={note}
              onChange={(e) => write(e.target.value)}
            />
            {error && <p role="alert">{error}</p>}
            <div className="obs-head" style={{marginTop: 12}}>
              {deleting ? (
                <>
                  <Button onClick={() => remove(false)}>{t("取消")}</Button>
                  <Button onClick={() => persist()}>{t("确认删除全部处理记录")}</Button>
                </>
              ) : (
                <>
                  {status !== "confirmed" && (
                    <Button
                      disabled={busy}
                      onClick={() => persist({status: "confirmed", at: Date.now(), note: note.trim()})}
                    >
                      {status ? t("重新打开") : t("确认问题")}
                    </Button>
                  )}
                  {status === "confirmed" && (
                    <Button
                      disabled={!note.trim()}
                      onClick={() => persist({status: "confirmed", at: Date.now(), note: note.trim()})}
                    >
                      {t("追加记录")}
                    </Button>
                  )}
                  {(status === "confirmed" || status === "unchanged") && (
                    <Button
                      disabled={busy}
                      onClick={() => persist({status: "fixed", at: Date.now(), note: note.trim()})}
                    >
                      {t("标记已修复")}
                    </Button>
                  )}
                  {(status === "fixed" || status === "unchanged") && (
                    <Button disabled={busy} type="primary" onClick={() => void verify()}>
                      {t("验证修复")}
                    </Button>
                  )}
                  {status !== "ignored" && status !== "verified" && (
                    <Button
                      disabled={busy}
                      onClick={() => persist({status: "ignored", at: Date.now(), note: note.trim()})}
                    >
                      {t("忽略问题")}
                    </Button>
                  )}
                  {current && (
                    <Button disabled={busy} onClick={() => remove(true)}>
                      {t("删除记录")}
                    </Button>
                  )}
                </>
              )}
            </div>
          </div>
        </Modal>
      )}
    </Journal.Provider>
  );
}
