import {Button, Input, downloadText} from "@prism/ui";
import {useEffect, useState} from "react";
import {request} from "../../../api";
import {useChat} from "../../../stores/chat";
import {usePreferences} from "../../../preferences/Preferences";
import type {Conversation, Message} from "../../../types";
import {patchDesk} from "../tasks/taskState";
import {DiscoverScripts} from "../tasks/TaskAutomation";
type Controls = {
  check_steps?: {action: string; target?: string; selector: string; state: string}[];
  independent_review?: boolean;
  project_mode?: boolean;
  unattended?: boolean;
  continuations?: number;
  temporary: boolean;
  excluded: string[];
  calls: number;
  turns: number;
  seconds: number;
  test_script?: string;
  test_files?: string[];
};
type Action = "conflicts" | "coverage" | "reflect";
export function reviewInput(kind: Action, rows: Message[], draft: string) {
  const last = rows.map((m) => m.role).lastIndexOf("assistant");
  if (kind !== "conflicts" && last < 0) return "";
  const questions = rows
    .slice(0, kind === "conflicts" ? rows.length : last)
    .filter((m) => m.role === "user")
    .slice(-8)
    .map((m) => m.content.slice(0, 700));
  const target = kind === "conflicts" ? draft : rows[last].content;
  if (!target.trim()) return "";
  return (
    "历次要求：" +
    questions.join("\n---\n") +
    "\n" +
    (kind === "conflicts" ? "本次草稿" : "待检查回答") +
    "：" +
    target.slice(0, 9800)
  );
}
export function ConversationDesk({
  chat,
  close,
  owner,
}: {
  chat: Conversation;
  close: () => void;
  owner: string;
}) {
  const {t} = usePreferences();
  const rows = useChat((s) => s.messages);
  const busy = useChat((s) => s.busy);
  const input = useChat((s) => s.input);
  const [ids, select] = useState<string[]>([]);
  const [q, filter] = useState("");
  const [options, set] = useState<Controls>();
  const [note, report] = useState("");
  const [working, wait] = useState(false);
  const [result, show] = useState("");
  const [section, open] = useState<"目录" | "上下文" | "检查" | "预算">("目录");
  const path = "/conversations/" + encodeURIComponent(chat.id) + "/controls";
  useEffect(() => {
    let valid = true;
    void request<Controls>(path)
      .then((c) => {
        if (valid) set(c);
      })
      .catch((e) => {
        if (valid) report(String(e));
      });
    return () => {
      valid = false;
    };
  }, [path]);
  const visible = rows.filter(
    (m) => ["user", "assistant"].includes(m.role) && m.content.toLowerCase().includes(q.trim().toLowerCase()),
  );
  const selected = rows.filter((m) => ids.includes(m.id));
  const output = selected
    .map((m) => (m.role === "user" ? t("提问") : t("回答")) + "\n" + m.content)
    .join("\n\n");
  async function action(fn: () => Promise<void>) {
    wait(true);
    report("");
    try {
      await fn();
    } catch (e) {
      report(String(e));
    } finally {
      wait(false);
    }
  }
  function save(next: Controls) {
    void action(async () => {
      const updated = await request<Controls>(path, {method: "PUT", body: JSON.stringify(next)});
      set(updated);
      report(t("已保存，从下次运行生效。"));
    });
  }
  function append(value: string) {
    const state = useChat.getState();
    if (state.conversation?.id !== chat.id || state.busy) return;
    state.setInput([state.input, value].filter(Boolean).join("\n\n"));
    close();
  }
  async function review(kind: Action) {
    if (!options) return;
    const source = reviewInput(
      kind,
      rows.filter((m) => !options.excluded.includes(m.id)),
      input,
    );
    if (!source) {
      report(t("请先填写草稿或等待回答。"));
      return;
    }
    show("");
    const response = await request<{text: string}>(
      "/agents/" + encodeURIComponent(chat.agent_id) + "/text-assist",
      {method: "POST", body: JSON.stringify({kind, draft: source, conversation_id: chat.id})},
    );
    show(response.text);
  }
  return (
    <>
      <div className="chat-tools-nav">
        {(["目录", "上下文", "检查", "预算"] as const).map((k) => (
          <Button
            size="small"
            type={section === k ? "primary" : "text"}
            key={k}
            onClick={() => {
              open(k);
              report("");
            }}
          >
            {t(k)}
          </Button>
        ))}
      </div>
      {note && <small role="status">{note}</small>}
      {section === "预算" && options && (
        <Budget
          key={JSON.stringify(options)}
          agent={chat.agent_id}
          options={options}
          disabled={busy || working}
          apply={save}
        />
      )}
      {section === "检查" && (
        <>
          <small>
            {t(
              "每次额外调用一次模型。使用最近 8 条未排除的提问（每条前 700 字）及草稿或最近回答前 9800 字。不会自动修改原回答。",
            )}
          </small>
          <div className="chat-tools-nav">
            {(["conflicts", "coverage", "reflect"] as const).map((kind, i) => (
              <Button
                key={kind}
                size="small"
                disabled={working || busy || !options}
                onClick={() => void action(() => review(kind))}
              >
                {[t("草稿冲突检测"), t("回答完整性检查"), t("反思并生成纠正版")][i]}
              </Button>
            ))}
          </div>
          {working && <small>{t("正在检查…")}</small>}
          {result && (
            <>
              <Input.TextArea value={result} rows={12} onChange={(e) => show(e.target.value)} />
              <Button disabled={busy} onClick={() => append(result)}>
                {t("追加到草稿")}
              </Button>
            </>
          )}
        </>
      )}
      {section === "上下文" && options && (
        <>
          <Button
            disabled={busy || working}
            aria-pressed={options.temporary}
            onClick={() => save({...options, temporary: !options.temporary})}
          >
            {t("临时无记忆 · {0}", options.temporary ? t("已开启") : t("已关闭"))}
          </Button>
          <small>
            {t(
              "会话设置对后续运行生效。临时模式或存在排除项时，暂停长期记忆读写和摘要注入。仍保存聊天记录，其他消息中的引用及手动锁定内容仍可能发送。",
            )}
          </small>
          <strong>
            {t("历史消息 {0} · 排除 {1} · 其余按模型预算裁剪", rows.length, options.excluded.length)}
          </strong>
          <div className="chat-tools-nav">
            <Button
              size="small"
              disabled={busy || working || !ids.length}
              onClick={() => save({...options, excluded: Array.from(new Set([...options.excluded, ...ids]))})}
            >
              {t("排除所选")}
            </Button>
            <Button
              size="small"
              disabled={busy || working || !ids.length}
              onClick={() => save({...options, excluded: options.excluded.filter((id) => !ids.includes(id))})}
            >
              {t("恢复所选")}
            </Button>
            <Button
              size="small"
              disabled={busy || working || !options.excluded.length}
              onClick={() => save({...options, excluded: []})}
            >
              {t("清空排除")}
            </Button>
          </div>
        </>
      )}
      {(section === "目录" || section === "上下文") && (
        <>
          <Input value={q} placeholder={t("搜索提问与回答")} onChange={(e) => filter(e.target.value)} />
          <div className="chat-tools-nav">
            <Button size="small" onClick={() => select(visible.map((m) => m.id))}>
              {t("全选匹配")}
            </Button>
            <Button size="small" onClick={() => select([])}>
              {t("清空 ({0})", ids.length)}
            </Button>
            <Button
              size="small"
              disabled={!output}
              onClick={() =>
                void action(async () => {
                  await navigator.clipboard.writeText(output);
                  report(t("已复制"));
                })
              }
            >
              {t("复制")}
            </Button>
            <Button
              size="small"
              disabled={!output || busy}
              onClick={() =>
                append(
                  output
                    .split("\n")
                    .map((s) => "> " + s)
                    .join("\n"),
                )
              }
            >
              {t("引用")}
            </Button>
            <Button
              size="small"
              disabled={!owner || !output}
              onClick={() =>
                void action(async () => {
                  const key = "prism:marks:" + owner;
                  const marks = JSON.parse(localStorage.getItem(key) ?? "[]");
                  const next = selected
                    .map((m) => ({
                      cid: chat.id,
                      mid: m.id,
                      agent: chat.agent_id,
                      kind: "bookmark",
                      text: m.content.slice(0, 240),
                      tag: "",
                    }))
                    .filter(
                      (row) =>
                        !marks.some(
                          (m: typeof row) => m.cid === row.cid && m.mid === row.mid && m.kind === row.kind,
                        ),
                    );
                  localStorage.setItem(key, JSON.stringify([...next, ...marks]));
                  window.dispatchEvent(new Event("chat-shelf"));
                  report(t("新增书签 {0}", next.length));
                })
              }
            >
              {t("加书签")}
            </Button>
            <Button
              size="small"
              disabled={!output}
              onClick={() => downloadText(output, "conversation.md", "text/markdown;charset=utf-8")}
            >
              {t("导出 Markdown")}
            </Button>
          </div>
          {visible.map((m, i) => (
            <div className="desk-message" key={m.id}>
              <Button
                size="small"
                aria-pressed={ids.includes(m.id)}
                onClick={() => select(ids.includes(m.id) ? ids.filter((id) => id !== m.id) : [...ids, m.id])}
              >
                {ids.includes(m.id) ? t("已选") : t("选择")}
              </Button>
              <span title={m.content.slice(0, 1000)}>
                {i + 1} · {m.role === "user" ? t("问") : t("答")}{" "}
                {options?.excluded.includes(m.id) ? t("[已排除]") : ""} {m.content.slice(0, 95)}
              </span>
              <Button
                size="small"
                type="text"
                onClick={() => {
                  patchDesk(chat.id, {locate: m.id});
                  close();
                }}
              >
                {t("定位")}
              </Button>
            </div>
          ))}
        </>
      )}
    </>
  );
}
function Budget({
  agent,
  options,
  apply,
  disabled,
}: {
  options: Controls;
  agent: string;
  apply: (c: Controls) => void;
  disabled: boolean;
}) {
  const {t} = usePreferences();
  const [value, edit] = useState(options);
  return (
    <section className="chat-tools-row">
      <strong>{t("持续工作与独立复核")}</strong>
      <Button
        size="small"
        aria-pressed={!!value.project_mode}
        onClick={() => edit({...value, project_mode: !value.project_mode})}
      >
        {value.project_mode ? t("关闭项目模式") : t("开启项目模式")}
      </Button>
      <small>
        {t(
          "项目模式允许自动列出授权目录前两层，分析技术栈和相关路径，并在代码变更后生成单元测试。回归测试使用下方配置的脚本和文件。开启独立复核可检查需求覆盖率。",
        )}
      </small>
      <Button
        size="small"
        aria-pressed={!!value.unattended}
        onClick={() => edit({...value, unattended: !value.unattended})}
      >
        {value.unattended ? t("关闭无人值守") : t("开启无人值守")}
      </Button>
      <small>
        {t("允许服务重启后从同机安全断点继续。临时对话、排除上下文、待审批和写入状态不明时不自动恢复。")}
      </small>
      <small>
        {t(
          "使用当前模型单独生成验收标准并复核草稿，会额外消耗 Token。配置专用知识复核的 Agent 优先使用原有规则。遇到审批、阻塞或预算上限时停止。",
        )}
      </small>
      <Button
        size="small"
        aria-pressed={!!value.independent_review}
        onClick={() => edit({...value, independent_review: !value.independent_review})}
      >
        {value.independent_review ? t("关闭独立复核") : t("开启独立复核")}
      </Button>
      {value.independent_review && (
        <div className="chat-tools-nav">
          <small>{t("遗漏补做上限")}</small>
          {[0, 1, 2, 3, 4, 5].map((n) => (
            <Button
              size="small"
              key={n}
              type={(value.continuations ?? 0) === n ? "primary" : "text"}
              onClick={() => edit({...value, continuations: n})}
            >
              {n ? t("{0} 轮", n) : t("仅复核")}
            </Button>
          ))}
        </div>
      )}
      <strong>{t("每次运行上限")}</strong>
      <small>{t("0 沿用服务端设置，不能提高系统上限。运行时间在执行边界检查。")}</small>
      {(["seconds", "turns", "calls"] as const).map((key, i) => (
        <div key={key}>
          {[t("秒数"), t("模型轮次"), t("工具调用次数")][i]}
          <Input
            type="number"
            min={0}
            value={String(value[key])}
            onChange={(e) => edit({...value, [key]: Number(e.target.value)})}
          />
        </div>
      ))}
      <strong>{t("修改后自动验收")}</strong>
      {value.project_mode && (
        <>
          <strong>{t("本地预览交互验收")}</strong>
          <small>
            {t("填写 CSS 选择器，按顺序点击并检查目标元素可见。仅用于已授权的本地预览，避免提交或删除操作。")}
          </small>
          {(value.check_steps ?? []).map((step, i) => (
            <div key={i}>
              <Input
                aria-label={t("点击目标 {0}", i + 1)}
                placeholder={t("点击目标，如 #open")}
                value={step.target ?? ""}
                onChange={(e) =>
                  edit({
                    ...value,
                    check_steps: value.check_steps?.map((s, j) =>
                      j === i ? {...s, target: e.target.value} : s,
                    ),
                  })
                }
              />
              <Input
                aria-label={t("可见元素 {0}", i + 1)}
                placeholder={t("预期可见，如 #panel")}
                value={step.selector}
                onChange={(e) =>
                  edit({
                    ...value,
                    check_steps: value.check_steps?.map((s, j) =>
                      j === i ? {...s, selector: e.target.value} : s,
                    ),
                  })
                }
              />
              <Button
                size="small"
                onClick={() => edit({...value, check_steps: value.check_steps?.filter((_, j) => i !== j)})}
              >
                {t("移除")}
              </Button>
            </div>
          ))}
          <Button
            size="small"
            disabled={(value.check_steps?.length ?? 0) >= 8}
            onClick={() =>
              edit({
                ...value,
                check_steps: [
                  ...(value.check_steps ?? []),
                  {action: "click", target: "", selector: "", state: "visible"},
                ],
              })
            }
          >
            {t("添加交互步骤")}
          </Button>
        </>
      )}
      <DiscoverScripts
        agent={agent}
        choose={(test_script) =>
          edit({
            ...value,
            test_script,
            test_files: Array.from(new Set(["package.json", ...(value.test_files ?? [])])),
          })
        }
      />
      <small>
        {t(
          "本会话修改后，使用隔离执行器运行 npm 脚本。检查失败时 AI 可修复再检查，最多自动检查 3 次。本地目录需编辑授权和 workspace.run_script 策略许可。",
        )}
      </small>
      <div className="chat-tools-nav">
        {["", "test", "check", "build"].map((script) => (
          <Button
            size="small"
            key={script}
            type={(value.test_script ?? "") === script ? "primary" : "text"}
            onClick={() => edit({...value, test_script: script})}
          >
            {script || t("关闭")}
          </Button>
        ))}
      </div>
      {value.test_script && (
        <>
          <small>{t("验收文件，每行一个项目相对路径，必须包含 package.json（最多 128 个）。")}</small>
          <Input.TextArea
            aria-label={t("验收文件")}
            placeholder={"package.json\nsrc/index.js\ntest/index.js"}
            rows={5}
            value={(value.test_files ?? []).join("\n")}
            onChange={(e) => edit({...value, test_files: e.target.value.split("\n")})}
          />
        </>
      )}
      <Button
        disabled={
          disabled ||
          value.check_steps?.some((s) => !s.selector.trim() || (s.action === "click" && !s.target?.trim())) ||
          (!!value.test_script && !value.test_files?.some((p) => p.trim() === "package.json"))
        }
        onClick={() =>
          apply({
            ...value,
            test_files: value.test_script
              ? Array.from(new Set(value.test_files?.map((p) => p.trim()).filter(Boolean)))
              : [],
          })
        }
      >
        {t("保存预算")}
      </Button>
    </section>
  );
}
