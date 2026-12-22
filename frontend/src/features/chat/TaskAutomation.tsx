import {Button, Drawer, Input, Popconfirm} from "@prism/ui";
import {useEffect, useState} from "react";
import {api, request} from "../../api";
import {useChat} from "../../stores/chat";
import type {RunProgress} from "../../client/runProgress";

export function phaseName(p: RunProgress | undefined | null) {
  if (p?.tool && !p.status)
    return (/test|check|verify|validate|run_script/.test(p.tool) ? "验证" : "执行") + " · " + p.tool;
  if (p?.capabilities?.phase === "replan") return "调整计划";
  if (p?.capabilities?.phase === "fallback") return "整理结果";
  if (p?.output === "reasoning") return "思考中";
  if (p?.output === "answer") return "生成回答";
  return p?.turn ? "规划中" : "等待响应";
}
type Step = {content: string; status: string};
export function PlanEditor({
  todos,
  apply,
  disabled,
}: {
  todos: Step[];
  apply: (s: string) => void;
  disabled: boolean;
}) {
  const [open, set] = useState(false);
  const [steps, update] = useState<string[]>([]);
  const [original, remember] = useState("");
  const draft =
    "请更新任务计划，保留已完成步骤和必要审批，未完成部分按以下顺序替换并执行。若依赖或授权不足先说明。\n" +
    steps.map((s, i) => i + 1 + ". " + s.trim()).join("\n");
  const changed = original !== JSON.stringify(todos);
  function start() {
    remember(JSON.stringify(todos));
    update(todos.filter((t) => t.status !== "completed").map((t) => t.content));
    set(true);
  }
  function move(i: number, delta: number) {
    const next = steps.slice();
    next.splice(i, 1);
    next.splice(i + delta, 0, steps[i]);
    update(next);
  }
  return (
    <>
      <Button size="small" disabled={disabled} onClick={start}>
        编辑步骤
      </Button>
      <Drawer title="编辑任务计划" open={open} onClose={() => set(false)}>
        <div className="chat-tools">
          {todos
            .filter((t) => t.status === "completed")
            .map((t, i) => (
              <small key={i}>已完成 · {t.content}</small>
            ))}
          {steps.map((s, i) => (
            <div className="plan-editor-row" key={i}>
              <Input
                aria-label={"步骤 " + (i + 1)}
                value={s}
                onChange={(e) => update(steps.map((v, j) => (j === i ? e.target.value : v)))}
              />
              <Button size="small" disabled={!i} onClick={() => move(i, -1)}>
                上移
              </Button>
              <Button size="small" disabled={i === steps.length - 1} onClick={() => move(i, 1)}>
                下移
              </Button>
              <Button size="small" onClick={() => update(steps.filter((_, j) => i !== j))}>
                删除
              </Button>
            </div>
          ))}
          <Button disabled={steps.length >= 20} onClick={() => update([...steps, ""])}>
            新增步骤
          </Button>
          {changed && <Button onClick={start}>计划已变化，载入最新步骤</Button>}
          <small>先生成补充要求，确认发送后由 Agent 更新待办。{draft.length}/2000</small>
          <Button
            type="primary"
            disabled={
              changed || disabled || !steps.length || steps.some((s) => !s.trim()) || draft.length > 2000
            }
            onClick={() => {
              apply(draft);
              set(false);
            }}
          >
            生成调整指令
          </Button>
        </div>
      </Drawer>
    </>
  );
}

type Queue = {
  due?: number | null;
  revision: number;
  running: string;
  paused: boolean;
  items: {id: string; text: string}[];
  notice: string;
};
export function ServerQueue({id, busy}: {id: string; busy: boolean}) {
  const [state, set] = useState<Queue>();
  const [draft, type] = useState("");
  const [working, wait] = useState(false);
  const [error, report] = useState("");
  const [revision, refresh] = useState(0);
  const path = "/conversations/" + encodeURIComponent(id) + "/outbox";
  // biome-ignore lint/correctness/useExhaustiveDependencies: Manual refresh restarts polling.
  useEffect(() => {
    let valid = true;
    let timer: ReturnType<typeof setTimeout>;
    async function load() {
      try {
        const result = await request<Queue>(path);
        if (!valid) return;
        set((old) => (!old || result.revision >= old.revision ? result : old));
        if (result.running || result.due) timer = setTimeout(() => void load(), 2500);
      } catch (e) {
        if (valid) report(String(e));
      }
    }
    void load();
    return () => {
      valid = false;
      clearTimeout(timer);
    };
  }, [path, revision]);
  async function change(action: string, item?: string, delay?: number) {
    if (!state || working) return;
    wait(true);
    report("");
    try {
      const updated = await request<Queue>(path, {
        method: "POST",
        body: JSON.stringify({
          revision: state.revision,
          action,
          item,
          delay,
          text: action === "add" ? draft : "",
        }),
      });
      set(updated);
      if (action === "add") type("");
    } catch (e) {
      report(String(e));
    } finally {
      wait(false);
      refresh((n) => n + 1);
    }
  }
  return (
    <section className="chat-tools-row">
      <strong>服务端队列 · {state?.items.length ?? 0}/20</strong>
      <small>
        只发送已保存的文字，不附带本机锁定内容。手动启动当前批次，关闭客户端仍可继续。中断或审批时暂停，重启后先核对记录。
      </small>
      <Input.TextArea
        rows={2}
        maxLength={12000}
        aria-label="服务端待发送内容"
        value={draft}
        disabled={working}
        onChange={(e) => type(e.target.value)}
      />
      <div className="chat-tools-nav">
        <Button
          size="small"
          disabled={!draft.trim() || working || !state || !!state.due || state.items.length >= 20}
          onClick={() => void change("add")}
        >
          保存到服务端
        </Button>
        <Button
          size="small"
          disabled={
            busy || working || !state?.items.length || !!state.running || !!state.notice || !!state.due
          }
          onClick={() => void change("start")}
        >
          启动批次
        </Button>
        {!!state?.items.length &&
          !state.running &&
          !state.notice &&
          (state.due ? (
            <Button size="small" disabled={working} onClick={() => void change("pause")}>
              取消定时 · {new Date(state.due * 1000).toLocaleString()}
            </Button>
          ) : (
            [1, 15, 60].map((n) => (
              <Button
                key={n}
                size="small"
                disabled={working}
                onClick={() => void change("schedule", undefined, n * 60)}
              >
                {n} 分钟后启动
              </Button>
            ))
          ))}
        {state?.running && (
          <Button size="small" disabled={working || state.paused} onClick={() => void change("pause")}>
            {state.paused ? "本条结束后暂停" : "暂停后续"}
          </Button>
        )}
        <Button size="small" onClick={() => refresh((n) => n + 1)}>
          刷新队列
        </Button>
        <Button
          size="small"
          disabled={busy || !!state?.running}
          onClick={() => {
            const chat = useChat.getState();
            if (chat.conversation?.id === id) void chat.open(chat.conversation);
          }}
        >
          重新载入对话
        </Button>
      </div>
      {error && <small role="alert">{error}</small>}
      {state?.notice && <small role="status">{state.notice}</small>}
      {state?.items.map((m, i) => (
        <div key={m.id}>
          <p>
            {m.id === state.running ? "执行中 · " : i + 1 + ". "}
            {m.text}
          </p>
          {!state.running && !state.notice && !state.due && (
            <Button size="small" disabled={working} onClick={() => void change("remove", m.id)}>
              移除
            </Button>
          )}
          {!i && (state.notice || state.running) && (
            <Popconfirm
              title="核对过执行记录？仅移除本条，不撤销已执行操作。"
              onConfirm={() => void change("acknowledge", m.id)}
            >
              <Button size="small" disabled={working}>
                核对后移除中断项
              </Button>
            </Popconfirm>
          )}
        </div>
      ))}
    </section>
  );
}
export function scriptsOf(source: string) {
  const data = JSON.parse(source);
  return ["test", "check", "build"].filter(
    (k) =>
      typeof data?.scripts?.[k] === "string" &&
      data.scripts[k].trim() &&
      !/no test specified/i.test(data.scripts[k]),
  );
}
export function DiscoverScripts({agent, choose}: {agent: string; choose: (value: string) => void}) {
  const [scripts, list] = useState<string[]>([]);
  const [note, report] = useState("");
  async function inspect() {
    list([]);
    report("正在读取根目录 package.json…");
    try {
      const blob = await api.workspaceFile(agent, "package.json");
      if (blob.size > 512000) throw new Error("清单过大，请手动配置");
      const result = scriptsOf(await blob.text());
      list(result);
      report(result.length ? "选择已发现的脚本，再补全依赖文件。" : "未找到支持的 npm 脚本");
    } catch (e) {
      report(String(e));
    }
  }
  return (
    <>
      <Button size="small" onClick={() => void inspect()}>
        自动发现检查脚本
      </Button>
      <small>{note}</small>
      <div className="chat-tools-nav">
        {scripts.map((s) => (
          <Button key={s} size="small" onClick={() => choose(s)}>
            npm run {s}
          </Button>
        ))}
      </div>
    </>
  );
}
