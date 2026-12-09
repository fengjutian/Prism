/**
 * DiceBear 头像：本地生成确定性 SVG，不请求第三方服务。
 *
 * 为什么不用 DiceBear 官方 HTTP API：
 *   1. 桌面端（Tauri）要能离线用，官方 API 断了头像就全空；
 *   2. seed 是用户标识，发到第三方等于泄露；
 *   3. 本地生成没有网络抖动，列表里几十个头像不会排队。
 *
 * 同一个 seed 永远得到同一张脸——后端换语言、换风格都不用改，
 * 因为 seed 由调用方决定（Agent 用 id）。
 *
 * 为什么懒加载：@dicebear/core 加上风格定义打包后约 200KB（未压缩），
 * 静态 import 会把它塞进首屏的公共 chunk。而头像只是列表里的小图，
 * 晚几十毫秒渲染没人看得出来，首屏却能少背这些体积。
 */
import {useEffect, useState} from "react";
import type {DiceAvatarKind} from "./diceAvatarCore";

export type {DiceAvatarKind} from "./diceAvatarCore";

export type DiceAvatarProps = {
  /** 决定头像长相的字符串。同一个 seed 永远得到同一张脸。 */
  seed: string;
  kind?: DiceAvatarKind;
  size?: number;
  shape?: "circle" | "square";
  className?: string;
  /** 无障碍标签；不给则视为纯装饰（aria-hidden）。 */
  title?: string;
};

/**
 * 渲染内联 SVG。
 *
 * 用 img + data URI 而不是 dangerouslySetInnerHTML：
 * 后者把 SVG 字符串当 HTML 解析，一旦上游库改了一旦过滤就可能变成注入面，
 * 而 img 里的 SVG 是独立的文档，脚本不会执行。
 */
export function DiceAvatar({
  seed,
  kind = "agent",
  size = 32,
  shape = "circle",
  className,
  title,
}: DiceAvatarProps) {
  const [src, setSrc] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    void import("./diceAvatarCore")
      .then((core) => {
        if (cancelled) return;
        setSrc(core.diceAvatarDataUri(seed, kind, Math.max(size, 64)));
      })
      .catch(() => {
        // 生成失败时保持 src 为 null，头像位置留空而不是显示破图。
      });
    return () => {
      cancelled = true;
    };
  }, [seed, kind, size]);

  const classNames = `ui-avatar ui-avatar-${shape} ui-avatar-dice${className ? ` ${className}` : ""}`;

  if (!src) {
    // 加载中的占位：保持占位尺寸，避免列表行高跳动。
    return <span className={classNames} style={{width: size, height: size}} aria-hidden="true" />;
  }
  return (
    <img
      className={classNames}
      src={src}
      width={size}
      height={size}
      alt={title ?? ""}
      aria-hidden={title ? undefined : true}
      decoding="async"
    />
  );
}
