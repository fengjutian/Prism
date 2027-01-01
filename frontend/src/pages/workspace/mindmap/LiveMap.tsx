import {Button} from "@prism/ui";
import {withoutEvidence} from "./evidence";
import {useEffect, useRef, useState} from "react";
import {api, sendMessageStream} from "../../../api";
import {usePreferences} from "../../../preferences/Preferences";
import {useWorkspace} from "../../../stores/workspace";
import {installExpert, mindMapExpert} from "./expert";
import {blank, merge, parseMap, topic, type MapDoc, type Topic} from "./model";

export function streamedTree(raw: string, final: boolean): Topic | undefined {
  if (raw.length > 300000) throw Error();
  const rows = raw.split(/\r?\n/);
  if (!final) rows.pop();
  const stack: Topic[] = [];
  let count = 0;
  for (const line of rows) {
    if (!line.trim() || line.trim().startsWith("```")) continue;
    const tuple: unknown = JSON.parse(line);
    if (!Array.isArray(tuple) || tuple.length !== 2) throw Error();
    const [depth, title] = tuple;
    if (
      !Number.isInteger(depth) ||
      depth < 0 ||
      depth > stack.length ||
      depth >= 12 ||
      (!depth && count) ||
      ++count > 500 ||
      typeof title !== "string" ||
      !title.trim() ||
      Array.from(title).length > 100
    )
      throw Error();
    const child = topic(title.trim());
    if (depth) stack[depth - 1].children.push(child);
    stack.length = depth;
    stack.push(child);
  }
  return stack[0];
}
type Props = {
  doc: MapDoc;
  node: Topic;
  revision: string;
  prompt: string;
  apply: (next: MapDoc) => void;
  preview?: (next: Topic | undefined) => void;
};
export function LiveMap({doc, node, revision, prompt, apply, preview}: Props) {
  const {t, language} = usePreferences();
  const agent = useWorkspace((s) => mindMapExpert(s.agents));
  const active = useRef<{chat?: string; run?: string} | undefined>(undefined);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [proposal, setProposal] = useState<{root: Topic; base: string; target?: string}>();
  useEffect(() => {
    preview?.(proposal?.root);
  }, [preview, proposal]);
  useEffect(() => () => preview?.(undefined), [preview]);
  function cancel() {
    const job = active.current;
    active.current = undefined;
    if (job?.chat && job.run)
      void api
        .cancelChatRun(job.chat, job.run)
        .catch(() => setError(t("已停止预览，请在对话中确认任务状态。")));
  }
  useEffect(
    () => () => {
      const job = active.current;
      active.current = undefined;
      if (job?.chat && job.run) void api.cancelChatRun(job.chat, job.run).catch(() => undefined);
    },
    [],
  );
  async function generate(branch: boolean, operation: string) {
    if (active.current) return;
    const job: {chat?: string; run?: string} = {};
    active.current = job;
    setBusy(true);
    setProposal(undefined);
    setError("");
    try {
      const expert = agent ?? (await installExpert(language));
      if (active.current !== job) return;
      const chat = await api.createConversation(expert.id, "ask");
      if (active.current !== job) return;
      job.chat = chat.id;
      const instruction = t(
        "导图实时预览。仅返回逐行 JSON，每行格式为 [层级,标题]，从唯一的 0 级根节点开始，按深度优先输出，不跳级。最多 100 个节点，标题不超过 60 字。不要写文件，不要解释。任务：{0}。参考数据：{1}",
        operation,
        branch ? JSON.stringify(node, withoutEvidence) : "",
      );
      let text = "",
        complete = "",
        failed = false;
      const show = (raw: string, final: boolean) => {
        const root = streamedTree(raw, final);
        if (!root) {
          if (final) throw Error();
          return;
        }
        if (branch) root.id = node.id;
        setProposal({root, base: revision, target: branch ? node.id : undefined});
      };
      await sendMessageStream(chat.id, instruction, {
        onStarted(id) {
          job.run = id;
          if (active.current !== job) void api.cancelChatRun(chat.id, id).catch(() => undefined);
        },
        onDelta(delta) {
          if (active.current !== job) return;
          text += delta;
          if (delta.includes("\n")) {
            try {
              show(text, false);
            } catch {
              /* Verify the completed response before applying. */
            }
          }
        },
        onCompleted(result) {
          complete = result.assistant_message.content;
        },
        onError() {
          failed = true;
        },
        onEnd(status) {
          if (["cancelled", "failed", "aborted"].includes(status)) failed = true;
        },
      });
      if (active.current !== job) return;
      if (failed || !complete) throw Error();
      show(complete, true);
    } catch {
      if (active.current === job) {
        setProposal(undefined);
        setError(t("未收到有效导图，请重试或转到对话。"));
      }
    } finally {
      if (active.current === job) {
        active.current = undefined;
        setBusy(false);
      }
    }
  }
  function accept() {
    if (!proposal) return;
    try {
      if (proposal.base !== revision) throw Error();
      const next = {...blank(proposal.root.text), root: proposal.root};
      apply(
        proposal.target
          ? merge(doc, {...next, base: `${proposal.base}:${proposal.target}`}, revision)
          : parseMap(JSON.stringify(next)),
      );
      setProposal(undefined);
    } catch {
      setError(t("原图已更改或分支不匹配，请重新生成。"));
    }
  }
  const rows: {n: Topic; depth: number}[] = [];
  function flatten(n: Topic, depth: number) {
    rows.push({n, depth});
    for (const child of n.children) flatten(child, depth + 1);
  }
  if (proposal) flatten(proposal.root, 0);
  return (
    <>
      <div className="mm-row">
        <Button type="primary" disabled={busy || !prompt.trim()} onClick={() => void generate(false, prompt)}>
          {t("实时生成")}
        </Button>
        <Button disabled={busy} onClick={() => void generate(true, prompt.trim() || t("展开两层"))}>
          {t("预览分支修改")}
        </Button>
        {[t("补充遗漏"), t("精简去重"), t("拆解为工作任务"), t("分析潜在风险")].map((label) => (
          <Button key={label} disabled={busy} size="small" onClick={() => void generate(true, label)}>
            {label}
          </Button>
        ))}
      </div>
      {busy && (
        <Button
          onClick={() => {
            cancel();
            setBusy(false);
            setProposal(undefined);
          }}
        >
          {t("停止生成")}
        </Button>
      )}
      {error && <p role="alert">{error}</p>}
      {proposal && (
        <div className="mm-proposal">
          <strong>{t("预览 · {0} 个节点", rows.length)}</strong>
          {rows.map(({n, depth}) => (
            <div key={n.id} style={{paddingInlineStart: depth * 12}}>
              {depth ? "└ " : ""}
              {n.text}
            </div>
          ))}
          {!busy && (
            <div className="mm-row">
              <Button type="primary" onClick={accept}>
                {proposal.target ? t("应用分支修改") : t("替换当前导图")}
              </Button>
              <Button onClick={() => setProposal(undefined)}>{t("放弃预览")}</Button>
            </div>
          )}
        </div>
      )}
    </>
  );
}
