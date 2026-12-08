/**
 * Agent 头像：优先用上传的自定义头像，没有就回退到 DiceBear 生成图。
 *
 * 自定义头像走鉴权接口，不能直接塞进 `<img src>`（浏览器不会带 Authorization），
 * 所以先 fetch 成 blob URL。`avatar_sha256` 变化会触发重新拉取；
 * 同一个 (agentId, sha) 在 api 层有缓存，列表滚动不会重复请求。
 *
 * 位置说明：本文件依赖 `api` 与业务类型，属于**应用组件**，不放进 `shared/ui` 设计系统。
 */
import {useEffect, useState} from "react";
import {api} from "../../api";
import type {Agent} from "../../types";
import {DiceAvatar} from "../ui/DiceAvatar";

export function AgentAvatar({
  agent,
  size = 32,
  shape = "circle",
  className,
  title,
}: {
  agent: Pick<Agent, "id" | "avatar_sha256">;
  size?: number;
  shape?: "circle" | "square";
  className?: string;
  title?: string;
}) {
  const sha = agent.avatar_sha256 ?? "";
  const [src, setSrc] = useState<string | null>(null);

  useEffect(() => {
    if (!sha) {
      setSrc(null);
      return;
    }
    let cancelled = false;
    void api
      .agentAvatarUrl(agent.id, sha)
      .then((url) => {
        if (!cancelled) setSrc(url);
      })
      .catch(() => {
        /* 拉取失败回退到生成头像 */
      });
    return () => {
      cancelled = true;
    };
  }, [agent.id, sha]);

  if (src) {
    return (
      <img
        className={`ui-avatar ui-avatar-${shape}${className ? ` ${className}` : ""}`}
        src={src}
        width={size}
        height={size}
        alt={title ?? ""}
        aria-hidden={title ? undefined : true}
        decoding="async"
        style={{objectFit: "cover"}}
      />
    );
  }
  return (
    <DiceAvatar seed={agent.id} kind="agent" size={size} shape={shape} className={className} title={title} />
  );
}
