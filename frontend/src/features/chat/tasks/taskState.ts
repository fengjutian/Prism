import {create} from "zustand";
import {cleanLocal} from "../workspace/projectState";
import type {Conversation, Message, ToolResultEntry} from "../../../types";

export type Task = {id: number; text: string};
type Criteria = {label: string; passed: boolean};
type Desk = {
  storageFailed?: boolean;
  edit?: string;
  correction?: string;
  locate?: string;
  findQuery?: string;
  queue: Task[];
  paused: boolean;
  criteria: Criteria[];
  versions: Pick<Conversation, "id" | "title">[];
  criteriaDraft: string;
};
export const emptyDesk: Desk = {queue: [], paused: false, criteria: [], versions: [], criteriaDraft: ""};
export const useTasks = create<{byId: Record<string, Desk>}>(() => ({byId: {}}));
export const deskFor = (id: string) => useTasks.getState().byId[id] ?? emptyDesk;
let scope = "";
export const deskOwner = () => scope;
export const notificationsKey = () => (scope ? `prism:chat:notify:${encodeURIComponent(scope)}` : "");
export function notifyRun(runId: string, text: string) {
  try {
    if (
      !scope ||
      document.visibilityState !== "hidden" ||
      typeof Notification === "undefined" ||
      Notification.permission !== "granted" ||
      localStorage.getItem(notificationsKey()) !== "yes"
    )
      return;
    new Notification("Prism", {body: text, tag: `run-${runId}`});
  } catch {
    /* In-app notices remain available without desktop support. */
  }
}
const storageKey = (id: string) => `prism:chat:v1:${encodeURIComponent(scope)}:${encodeURIComponent(id)}`;
export function restoreDesk(owner: string, id: string) {
  if (!owner) return;
  if (scope && scope !== owner) useTasks.setState({byId: {}});
  scope = owner;
  if (useTasks.getState().byId[id]) return;
  try {
    const raw = localStorage.getItem(storageKey(id));
    if (!raw) return;
    const data = JSON.parse(raw);
    const desk: Desk = {
      ...emptyDesk,
      paused: true,
      queue: data.queue
        .slice(0, 20)
        .filter((t: Task) => typeof t?.text === "string" && t.text.trim())
        .map((t: Task) => ({id: ++next, text: t.text})),
      criteria: data.criteria
        .slice(0, 20)
        .filter((c: Criteria) => typeof c?.label === "string" && typeof c.passed === "boolean"),
      criteriaDraft: typeof data.criteriaDraft === "string" ? data.criteriaDraft : "",
      versions: data.versions.filter(
        (v: Conversation) => typeof v?.id === "string" && typeof v.title === "string",
      ),
    };
    useTasks.setState(({byId}) => ({byId: {...byId, [id]: desk}}));
  } catch {
    useTasks.setState(({byId}) => ({byId: {...byId, [id]: {...emptyDesk, storageFailed: true}}}));
  }
}
function saveDesk(id: string, desk: Desk) {
  if (!scope) return;
  try {
    const {queue, criteria, criteriaDraft, versions} = desk;
    if (!queue.length && !criteria.length && !criteriaDraft && !versions.length)
      localStorage.removeItem(storageKey(id));
    else
      localStorage.setItem(
        storageKey(id),
        JSON.stringify({
          queue,
          criteria,
          criteriaDraft,
          versions: versions.map(({id, title}) => ({id, title})),
        }),
      );
    desk.storageFailed = false;
  } catch {
    desk.storageFailed = true;
  }
}
export function patchDesk(id: string, patch: Partial<Desk>) {
  const desk = {...deskFor(id), ...patch};
  if (patch.queue || patch.criteria || patch.versions || patch.criteriaDraft !== undefined)
    saveDesk(id, desk);
  useTasks.setState(({byId}) => ({byId: {...byId, [id]: desk}}));
}
export function forgetDesk(id?: string) {
  if (!id) {
    scope = "";
    useTasks.setState({byId: {}});
    return;
  }
  const byId = {...useTasks.getState().byId};
  try {
    cleanLocal(scope, id);
  } catch {
    /* Storage may be disabled. */
  }
  saveDesk(id, {...emptyDesk});
  delete byId[id];
  for (const [key, value] of Object.entries(byId)) {
    if (value.versions.some((v) => v.id === id)) {
      byId[key] = {...value, versions: value.versions.filter((v) => v.id !== id)};
      saveDesk(key, byId[key]);
    }
  }
  useTasks.setState({byId});
}
export function linkVersions(source: Conversation, target: Conversation) {
  const versions = [
    ...new Map([...deskFor(source.id).versions, source, target].map((c) => [c.id, c])).values(),
  ];
  for (const item of versions) patchDesk(item.id, {versions});
}
let next = 0;
export function enqueue(id: string, text: string, busy: boolean) {
  const d = deskFor(id);
  if (!text.trim() || d.queue.length >= 20) return false;
  patchDesk(id, {
    queue: [...d.queue, {id: ++next, text: text.trim()}],
    paused: d.queue.length ? d.paused : !busy,
  });
  return true;
}
export function takeNext(id: string, manual = false) {
  const d = deskFor(id);
  if (!d.queue.length || (!manual && d.paused)) return;
  const [task, ...queue] = d.queue;
  patchDesk(id, {queue, paused: false});
  return task.text;
}
export function parseCriteria(text: string) {
  return [
    ...new Set(
      text
        .split(/\n/)
        .map((line) => line.replace(/^\s*(?:[-*]|\d+[.)、])?\s*/, "").trim())
        .filter(Boolean),
    ),
  ]
    .slice(0, 20)
    .map((label) => ({label, passed: false}));
}
export function assessmentFor(messages: Pick<Message, "role" | "content">[], criteria: {label: string}[]) {
  const rows = new Map<number, string>();
  if (!criteria.length) return rows;
  const suffix = "验收标准（逐项验证并提供依据）\n" + criteria.map((c) => "- " + c.label).join("\n");
  for (let i = messages.length - 1; i >= 0; i--) {
    if (messages[i].role !== "user" || !messages[i].content.endsWith(suffix)) continue;
    const reply = messages[i + 1];
    if (reply?.role === "assistant") {
      for (const match of reply.content.matchAll(
        /^\s*验收\s*(\d{1,2})[：:]\s*(通过|未通过|待确认)[，,、：: \t]+([^\n]+)/gm,
      )) {
        const index = Number(match[1]) - 1;
        if (index >= 0 && index < criteria.length && match[3].trim())
          rows.set(index, match[2] + " · " + match[3].trim());
      }
    }
    break;
  }
  return rows;
}

export function prepareTask(id: string, text: string) {
  const d = deskFor(id);
  if (!d.criteriaDraft.trim()) return text;
  const criteria = parseCriteria(d.criteriaDraft);
  if (!criteria.length) return text;
  patchDesk(id, {criteria, criteriaDraft: ""});
  return `${text}\n\n验收标准（逐项验证并提供依据）\n${criteria.map((c) => `- ${c.label}`).join("\n")}`;
}
export function handoff(messages: Message[], tools: ToolResultEntry[], id: string, interrupted?: string) {
  const users = messages.filter((m) => m.role === "user");
  const last = messages.filter((m) => m.role === "assistant").at(-1);
  const plan = tools
    .slice()
    .reverse()
    .find((t) => t.tool === "write_todos" && t.status === "succeeded");
  const todos = (plan?.result as {todos?: {content: string; status: string}[]} | undefined)?.todos;
  const lines = [
    "请接续上次任务。以下内容仅供参考，先核对当前状态，避免重复执行。",
    `原始目标\n${users[0]?.content.slice(0, 1200) ?? "未记录"}`,
    ...(users.length > 1
      ? [
          "最近要求\n" +
            users
              .slice(1)
              .slice(-4)
              .map((m) => m.content.slice(0, 600))
              .join("\n"),
        ]
      : []),
    `最近回复摘录\n${last?.content.slice(-2200) ?? "暂无回复"}`,
    ...(Array.isArray(todos)
      ? [
          "任务计划\n" +
            todos
              .map((t) => `${t.status} · ${t.content}`)
              .join("\n")
              .slice(0, 1500),
        ]
      : []),
    ...(tools.length
      ? [
          "最近工具执行\n" +
            tools
              .slice(-10)
              .map((t) => `${t.tool} · ${t.status} ${t.errorCode}`)
              .join("\n"),
        ]
      : []),
    ...(interrupted ? [`中断情况\n${interrupted}`] : []),
    ...deskFor(id).criteria.map((c) => (c.passed ? "[已确认] " : "[待验收] ") + c.label),
    "下一步\n请核对尚未完成的事项，按最新要求继续。",
  ];
  return lines.join("\n\n");
}
