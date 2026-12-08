/**
 * 当前用户的头像：有自定义头像就用；没有则回退到按显示名生成的内置头像。
 *
 * 与 `AgentAvatar` 同样的道理：头像接口要鉴权，浏览器不会给 `<img src>`
 * 带 Authorization，所以先 fetch 成 blob URL；`avatar_sha256` 变了才重新拉。
 *
 * 默认图不走首字母色块：同一批「AD」在列表里分不清，也容易被当成占位符。
 * 改用内置头像（DiceBear voxel-bot，CC0）后，每个人按名字得到确定性的一张脸。
 *
 * 位置说明：本文件依赖 `api` 与 profile store，属于**应用组件**，不放进 `shared/ui` 设计系统。
 */
import {useEffect, useState} from "react";
import {api} from "../../api";
import {useProfile} from "../../stores/profile";
import {BuiltinAvatar, defaultBuiltinAvatar} from "../ui/BuiltinAvatar";

export function UserAvatar({
  size = 20,
  shape = "circle",
  className,
  title,
}: {
  size?: number;
  shape?: "circle" | "square";
  className?: string;
  title?: string;
}) {
  const profile = useProfile((state) => state.profile);
  const load = useProfile((state) => state.load);
  const sha = profile?.avatar_sha256 ?? "";
  const [src, setSrc] = useState<string | null>(null);

  // 标题栏在 App 挂载时就要头像，这里顺手触发一次资料加载（store 内部去重）。
  useEffect(() => {
    if (profile) return;
    void load().catch(() => {
      /* 拿不到资料就继续用内置头像 */
    });
  }, [profile, load]);

  useEffect(() => {
    if (!sha) {
      setSrc(null);
      return;
    }
    let cancelled = false;
    void api
      .userAvatarUrl(sha)
      .then((url) => {
        if (!cancelled) setSrc(url);
      })
      .catch(() => {
        /* 拉取失败回退到内置头像 */
      });
    return () => {
      cancelled = true;
    };
  }, [sha]);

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
    <BuiltinAvatar
      preset={defaultBuiltinAvatar(profile?.name ?? "user")}
      size={size}
      shape={shape}
      className={className}
      title={title}
    />
  );
}
