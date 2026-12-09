/** 拼接 className，过滤掉 `false` / `null` / `undefined`。 */
export function cx(...parts: (string | false | null | undefined)[]) {
  return parts.filter(Boolean).join(" ");
}
