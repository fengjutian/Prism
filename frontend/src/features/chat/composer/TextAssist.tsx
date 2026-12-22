import {useState} from "react";
import type {ReactNode} from "react";
import {ApiError, request} from "../../../api";
import {usePreferences} from "../../../preferences/Preferences";
import {Button, Input, Modal} from "@prism/ui";

export function TextAssist({
  agentId,
  conversationId,
  kind,
  source,
  disabled,
  onApply,
  icon,
  className,
  variant,
}: {
  agentId: string;
  conversationId?: string;
  kind: "draft" | "title";
  source: string;
  disabled?: boolean;
  onApply: (text: string) => void | Promise<void>;
  /** 触发器可以按所在位置换样式：标题栏用默认小按钮，输入框工具带用无边框幽灵按钮。 */
  icon?: ReactNode;
  className?: string;
  variant?: "default" | "text";
}) {
  const {t} = usePreferences();
  const [open, setOpen] = useState(false);
  const [preview, setPreview] = useState("");
  const [original, setOriginal] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const alert = kind === "draft" ? t("无法润色草稿") : t("无法生成标题");
  const label = kind === "draft" ? t("润色草稿") : t("建议标题");

  /**
   * 把传输层/服务端错误翻成用户能行动的提示。
   *
   * 404 在本地开发里通常不是「内容不存在」，而是「这个后端进程还没加载这条路由」——
   * 直接甩 `ApiError: Not Found` 只会让人去翻前端代码。401/403、429、连不上同理，
   * 各给一句能照着做的下一步；认不出的错误才原样透出，避免把真实原因藏掉。
   */
  function describe(cause: unknown): string {
    if (cause instanceof ApiError) {
      if (cause.status === 404) return t("服务端没有这个接口，后端可能还是旧版本，重启后再试。");
      if (cause.status === 401 || cause.status === 403)
        return t("没有生成建议的权限，请重新登录或联系管理员。");
      if (cause.status === 422) return t("内容不能为空，先写点东西再试。");
      if (cause.status === 429) return t("请求太频繁，稍后再试。");
      if (cause.status === 0) return t("连不上服务端，检查后端是否在运行。");
    }
    return cause instanceof Error ? cause.message : String(cause);
  }

  async function generate(optimize = false) {
    if (busy) return;
    setOriginal(source);
    setOpen(true);
    setPreview("");
    setError("");
    setBusy(true);
    try {
      const result = await request<{text: string}>(`/agents/${agentId}/text-assist`, {
        method: "POST",
        body: JSON.stringify({
          kind: optimize ? "optimize" : kind,
          conversation_id: conversationId,
          ...(kind === "draft" ? {draft: source} : {}),
        }),
      });
      setPreview(result.text);
    } catch (cause) {
      setError(describe(cause));
    } finally {
      setBusy(false);
    }
  }

  async function apply() {
    if (busy || source !== original || !preview.trim()) return;
    setBusy(true);
    setError("");
    try {
      await onApply(preview);
      setOpen(false);
    } catch (cause) {
      setError(describe(cause));
    } finally {
      setBusy(false);
    }
  }

  function close() {
    if (busy) return;
    setOpen(false);
    setError("");
  }

  // 原文在弹窗打开后被改动：建议已经对不上草稿了，只能重新生成，不能应用。
  const stale = source !== original;

  return (
    <>
      <Button
        size="small"
        variant={variant}
        className={className}
        icon={icon}
        disabled={disabled || busy || (kind === "draft" && !source.trim())}
        onClick={() => void generate()}
      >
        {label}
      </Button>
      <Modal title={label} open={open} onCancel={close} footer={null}>
        {busy && <p role="status">{t("处理中…")}</p>}
        {error && (
          <p className="ui-field-error" role="alert">
            {alert}: {error}
          </p>
        )}
        {stale && (
          <p className="ui-field-error" role="status">
            {t("原文已变化，请重新生成建议。")}
          </p>
        )}
        {preview && (
          <Input.TextArea
            aria-label={t("建议预览")}
            value={preview}
            rows={kind === "title" ? 2 : 6}
            maxLength={kind === "title" ? 200 : 16000}
            disabled={busy}
            onChange={(event) => setPreview(event.target.value)}
          />
        )}
        {!busy && !error && !preview && <p className="muted">{t("还没有建议，点「重新生成」再试一次。")}</p>}
        <div className="text-assist-actions">
          {kind === "draft" && (
            <Button disabled={busy || disabled || stale} onClick={() => void generate(true)}>
              {t("优化目标与验收要求")}
            </Button>
          )}
          <Button disabled={busy} onClick={() => void generate()}>
            {t("重新生成")}
          </Button>
          <Button disabled={busy} onClick={close}>
            {t("取消")}
          </Button>
          <Button
            type="primary"
            disabled={busy || disabled || !preview.trim() || stale}
            onClick={() => void apply()}
          >
            {t("应用建议")}
          </Button>
        </div>
      </Modal>
    </>
  );
}
