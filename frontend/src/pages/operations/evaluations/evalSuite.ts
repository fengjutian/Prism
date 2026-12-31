import {api} from "../../../api";
import type {Run} from "../../../types";

export function redactEvalText(value: string) {
  return value
    .replace(/-----BEGIN [^\n]*PRIVATE KEY-----[\s\S]*?-----END [^\n]*PRIVATE KEY-----/gi, "[REDACTED]")
    .replace(/\bBearer\s+[^\s"',;]+/gi, "Bearer [REDACTED]")
    .replace(
      /(["']?(?:api[_-]?key|password|secret|(?:access[_-]?)?token|密码|密钥)["']?\s*[:=]\s*)(?:"[^"]*"|'[^']*'|[^\s,;]+)/gi,
      "$1[REDACTED]",
    )
    .replace(/\b(?:sk-|ghp_|github_pat_)[\w-]{8,}/g, "[REDACTED]")
    .replace(/[\w.+-]+@[\w.-]+\.[a-z]{2,}/gi, "[EMAIL]")
    .replace(/(?<!\d)(?:\+?86[- ]?)?1[3-9]\d{9}(?!\d)/g, "[PHONE]");
}

export async function sourcePrompt(
  run: Run,
  local: {conversationId: string; logLookup?: string; prompt: string} | null | undefined,
  valid: () => boolean,
) {
  const conversation = run.conversation_id;
  if (!conversation || run.status !== "failed") return "";
  const events = await api.runEvents(run.id, {offset: 0, limit: 200});
  if (!valid()) return "";
  const started = events.items.find(
    (e) => e.type === "run.started" && e.run_id === run.id && e.payload.conversation_id === conversation,
  );
  const id = started?.payload.user_message_id;
  if (typeof id !== "string" || !id) return "";
  if (local?.conversationId === conversation && local.logLookup === run.id && local.prompt.trim())
    return redactEvalText(local.prompt);
  let offset = 0;
  while (valid()) {
    const page = await api.messages(conversation, offset, 200);
    if (!valid()) break;
    const match = page.items.find(
      (m) => m.conversation_id === conversation && m.id === id && m.role === "user",
    );
    if (match) return redactEvalText(match.content);
    offset += page.items.length;
    if (!page.items.length || offset >= page.total) break;
  }
  return "";
}

export type EvalFields = {
  name: string;
  prompt: string;
  include: string;
  exclude: string;
  calls: string;
  duration: string;
};

function lines(text: string) {
  return Array.from(
    new Set(
      redactEvalText(text)
        .split(/\r?\n/)
        .map((s) => s.trim())
        .filter(Boolean),
    ),
  );
}

export function buildEvalSuite(fields: EvalFields) {
  const name = redactEvalText(fields.name.trim());
  const prompt = redactEvalText(fields.prompt.trim());
  const contains = lines(fields.include);
  const not_contains = lines(fields.exclude);
  if (
    !name ||
    name.length > 80 ||
    !prompt ||
    prompt.length > 30000 ||
    contains.some((s) => not_contains.some((n) => s.includes(n)))
  )
    return null;
  for (const value of [fields.calls, fields.duration]) {
    if (value !== "" && (!/^\d+$/.test(value) || !Number.isSafeInteger(Number(value)))) return null;
  }
  if (fields.duration !== "" && Number(fields.duration) === 0) return null;
  return {
    name: "regression",
    cases: [
      {
        name,
        prompt,
        allow_tools: [],
        expect: {
          run_status: "succeeded",
          contains,
          not_contains,
          ...(fields.calls !== "" ? {max_tool_calls: Number(fields.calls)} : {}),
          ...(fields.duration !== "" ? {max_duration_ms: Number(fields.duration)} : {}),
        },
      },
    ],
  };
}
