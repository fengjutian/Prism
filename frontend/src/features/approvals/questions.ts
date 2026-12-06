/** `ask_user_question` 的参数解析：审批页与远程审批共用。 */

export interface AskOption {
  label: string;
  description?: string;
}

export interface AskQuestion {
  question: string;
  header?: string;
  options: AskOption[];
  multi_select: boolean;
}

/** 从审批参数里读出问题；形状不对返回 null，退回普通审批界面。 */
export function readQuestions(arguments_: Record<string, unknown>): AskQuestion[] | null {
  const raw = arguments_.questions;
  if (!Array.isArray(raw) || raw.length === 0) return null;
  const questions: AskQuestion[] = [];
  for (const entry of raw) {
    if (!entry || typeof entry !== "object") return null;
    const record = entry as Record<string, unknown>;
    if (typeof record.question !== "string") return null;
    const options: AskOption[] = [];
    if (Array.isArray(record.options)) {
      for (const option of record.options) {
        if (!option || typeof option !== "object") continue;
        const item = option as Record<string, unknown>;
        if (typeof item.label !== "string") continue;
        options.push({
          label: item.label,
          description: typeof item.description === "string" ? item.description : undefined,
        });
      }
    }
    questions.push({
      question: record.question,
      header: typeof record.header === "string" ? record.header : undefined,
      options,
      multi_select: record.multi_select === true,
    });
  }
  return questions;
}
