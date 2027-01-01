import {Button, Input, Modal, Select} from "@prism/ui";
import {useEffect, useMemo, useRef, useState} from "react";
import {BookOpen, Users} from "lucide-react";
import {api, sendMessageStream, request} from "../../../api";
import {useWorkspace} from "../../../stores/workspace";
import {usePreferences} from "../../../preferences/Preferences";
import type {Agent, KnowledgeBase, Message, Page} from "../../../types";
import {installExpert, mindMapExpert} from "./expert";
import {combineIdeas, readContribution} from "./research";
import {MapPreview} from "./MapCanvas";
import type {MapDoc, Topic} from "./model";
import "./research.css";

type Props = {selected: Topic; revision: string; apply: (doc: MapDoc, append: boolean) => boolean};
type Entry = {id: string; name: string; root?: Topic; failed?: boolean};
type Job = {stopped: boolean; runs: Map<string, string>};
function stop(job?: Job) {
  if (!job) return;
  job.stopped = true;
  for (const [chat, run] of job.runs) void api.cancelChatRun(chat, run).catch(() => undefined);
}
async function consult(agent: Agent, prompt: string, bases: string[], job: Job) {
  const chat = await api.createConversation(
    agent.id,
    "ask",
    bases.length ? {knowledge_base_ids: bases} : undefined,
  );
  if (job.stopped) throw Error();
  let answer: Message | undefined;
  let failed = false;
  try {
    await sendMessageStream(chat.id, prompt, {
      onStarted(run) {
        job.runs.set(chat.id, run);
        if (job.stopped) stop(job);
      },
      onError() {
        failed = true;
      },
      onCompleted(data) {
        answer = data.assistant_message;
      },
      onEnd(status) {
        if (["failed", "cancelled", "aborted"].includes(status)) failed = true;
      },
    });
    if (failed || job.stopped || !answer) throw Error();
    return readContribution(answer, agent.name, bases);
  } finally {
    job.runs.delete(chat.id);
  }
}

export function ResearchPanel(props: Props) {
  const {t} = usePreferences();
  const [mode, setMode] = useState<"kb" | "team">();
  return (
    <>
      <Button icon={<BookOpen size={16} />} onClick={() => setMode("kb")}>
        {t("知识库导图")}
      </Button>
      <Button icon={<Users size={16} />} onClick={() => setMode("team")}>
        {t("专家头脑风暴")}
      </Button>
      {mode && <Session {...props} knowledge={mode === "kb"} close={() => setMode(undefined)} />}
    </>
  );
}

function Session({
  selected,
  revision,
  apply,
  knowledge,
  close,
}: Props & {knowledge: boolean; close: () => void}) {
  const {t, language} = usePreferences();
  const agents = useWorkspace((s) => s.agents);
  const [initial] = useState(revision);
  const [title, setTitle] = useState(selected.text === t("中心主题") ? "" : selected.text);
  const [ids, setIds] = useState<string[]>([]);
  const [bases, setBases] = useState<KnowledgeBase[]>([]);
  const [loading, setLoading] = useState(knowledge);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [entries, setEntries] = useState<Entry[]>([]);
  const [excluded, setExcluded] = useState<string[]>([]);
  const active = useRef<Job | undefined>(undefined);
  const expert = mindMapExpert(agents);
  useEffect(() => {
    let live = true;
    async function load() {
      const items: KnowledgeBase[] = [];
      for (;;) {
        const page = await request<Page<KnowledgeBase>>(`/knowledge-bases?limit=100&offset=${items.length}`);
        if (!live) return;
        items.push(...page.items);
        if (!page.items.length || items.length >= page.total) break;
      }
      setBases(items);
    }
    if (knowledge)
      void load()
        .catch(() => {
          if (live) setError(t("无法读取知识库列表，请检查访问权限。"));
        })
        .finally(() => {
          if (live) setLoading(false);
        });
    return () => {
      live = false;
      stop(active.current);
    };
  }, [knowledge, t]);
  const choices = knowledge
    ? bases.filter((b) => !b.allowed_agent_ids?.length || (expert && b.allowed_agent_ids.includes(expert.id)))
    : agents;
  const options = choices.map((a) => ({
    value: a.id,
    label: choices.some((b) => b.id !== a.id && b.name === a.name)
      ? `${a.name} · ${a.id.slice(0, 6)}`
      : a.name,
  }));
  const valid =
    ids.length >= (knowledge ? 1 : 2) &&
    ids.length <= 4 &&
    ids.every((id) => choices.some((a) => a.id === id));
  const preview = useMemo(() => {
    const trees = entries.flatMap((e) => (e.root && !excluded.includes(e.id) ? [e.root] : []));
    if (!trees.length) return;
    try {
      return combineIdeas(title.trim(), trees);
    } catch {
      return null;
    }
  }, [entries, excluded, title]);
  function reset() {
    setEntries([]);
    setExcluded([]);
    setError("");
  }
  async function start() {
    if (busy || !valid || !title.trim()) return;
    const job: Job = {stopped: false, runs: new Map()};
    active.current = job;
    reset();
    setBusy(true);
    try {
      const members = knowledge
        ? [expert ?? (await installExpert(language))]
        : agents.filter((a) => ids.includes(a.id));
      if (job.stopped) return;
      setEntries(members.map((a) => ({id: a.id, name: a.name})));
      const format = t(
        "仅输出逐行 JSON，每行一个 [层级,标题] 数组。第一行是唯一的 0 级根节点，按深度优先排列，不得跳级。最多 35 个节点，每个标题不超过 65 字。不要解释、调用工具或写文件。",
      );
      const prompt = knowledge
        ? t(
            "根据所选知识库整理主题「{0}」。每个有依据的节点标题末尾保留检索材料的原始引用标记，例如 [K1]，不得编造引用。没有依据时不要推测。{1}",
            title.trim(),
            format,
          )
        : t(
            "请从你的专业角度为「{0}」提出具体建议，首行根标题与主题一致。给出独立的思路、风险和验证方式。{1}",
            title.trim(),
            format,
          );
      await Promise.all(
        members.map(async (agent) => {
          let update: Partial<Entry>;
          try {
            update = {root: await consult(agent, prompt, knowledge ? ids : [], job)};
          } catch {
            update = {failed: true};
          }
          if (!job.stopped)
            setEntries((old) => old.map((item) => (item.id === agent.id ? {...item, ...update} : item)));
        }),
      );
    } catch {
      if (!job.stopped) setError(t("无法启动专家，请检查权限或模型配置。"));
    } finally {
      if (active.current === job) {
        active.current = undefined;
        setBusy(false);
      }
    }
  }
  function commit(append: boolean) {
    if (!preview || busy) return;
    if (initial !== revision) {
      setError(t("原图已更改或分支不匹配，请重新生成。"));
      return;
    }
    if (apply(preview, append)) close();
    else setError(t("合并后超出导图限制，请减少分支或层级。"));
  }
  return (
    <Modal
      open
      width={1000}
      title={knowledge ? t("知识库导图") : t("专家头脑风暴")}
      footer={null}
      onCancel={close}
    >
      <div className="mm-research">
        <div className="mm-research-fields">
          <strong>{t("研究主题")}</strong>
          <Input
            aria-label={t("研究主题")}
            maxLength={100}
            value={title}
            disabled={busy}
            onChange={(e) => {
              reset();
              setTitle(e.target.value);
            }}
          />
          <strong>{knowledge ? t("选择 1 至 4 个知识库") : t("选择 2 至 4 位专家")}</strong>
          {!loading && options.length <= 8 ? (
            <div className="mm-row">
              {options.map((option) => {
                const chosen = ids.includes(option.value);
                return (
                  <Button
                    key={option.value}
                    size="small"
                    type={chosen ? "primary" : "default"}
                    aria-pressed={chosen}
                    disabled={busy || (!chosen && ids.length >= 4)}
                    onClick={() => {
                      reset();
                      setIds(chosen ? ids.filter((id) => id !== option.value) : [...ids, option.value]);
                    }}
                  >
                    {option.label}
                  </Button>
                );
              })}
            </div>
          ) : (
            <Select
              mode="multiple"
              aria-label={knowledge ? t("选择知识库") : t("选择专家")}
              loading={loading}
              disabled={busy || loading}
              options={options}
              value={ids}
              onChange={(values: string[]) => {
                reset();
                setIds(values ?? []);
              }}
            />
          )}
          {!loading && !options.length && !error && (
            <p>{knowledge ? t("没有可访问的知识库") : t("暂无可选专家")}</p>
          )}
          {ids.length > 4 && <small>{t("最多选择 4 项")}</small>}
          <small>
            {knowledge
              ? t("使用对话检索，仅接收带有所选知识库引用的结果。引用可回查原文，建议核对结论。")
              : t("每位专家独立接收研究主题，使用各自的默认知识库。不会发送导图的其他节点。")}
          </small>
          {busy ? (
            <Button
              onClick={() => {
                stop(active.current);
                active.current = undefined;
                setBusy(false);
                setEntries((old) => old.filter((e) => e.root || e.failed));
              }}
            >
              {t("停止生成")}
            </Button>
          ) : (
            <Button type="primary" disabled={!valid || !title.trim()} onClick={() => void start()}>
              {knowledge ? t("检索并生成") : t("开始头脑风暴")}
            </Button>
          )}
          {entries.map((item) => (
            <div key={item.id} className="mm-contribution">
              <strong>{item.name}</strong>
              {item.failed ? (
                <small>
                  {knowledge ? t("未取得有效引用，请调整主题或知识库后重试。") : t("未返回有效分支")}
                </small>
              ) : item.root ? (
                <Button
                  size="small"
                  aria-pressed={!excluded.includes(item.id)}
                  onClick={() =>
                    setExcluded(
                      excluded.includes(item.id)
                        ? excluded.filter((id) => id !== item.id)
                        : [...excluded, item.id],
                    )
                  }
                >
                  {excluded.includes(item.id) ? t("加入导图") : t("移出导图")}
                </Button>
              ) : (
                <small>{t("正在生成…")}</small>
              )}
            </div>
          ))}
          {preview === null && <p role="alert">{t("合并后超出导图限制，请减少分支或层级。")}</p>}
          {error && <p role="alert">{error}</p>}
        </div>
        <div className="mm-research-stage">
          {preview ? (
            <MapPreview doc={preview} />
          ) : (
            <p>{t("生成结果会在这里预览。确认前不会修改当前导图。")}</p>
          )}
        </div>
      </div>
      <div className="mm-research-footer">
        <Button onClick={close}>{t("取消")}</Button>
        <Button disabled={busy || !preview} onClick={() => commit(false)}>
          {t("替换当前导图")}
        </Button>
        <Button type="primary" disabled={busy || !preview} onClick={() => commit(true)}>
          {t("添加到选中节点")}
        </Button>
      </div>
    </Modal>
  );
}
