/**
 * DiceBear 头像的生成逻辑（与 React 解耦，便于单测与非 React 场景复用）。
 *
 * 这个模块被 DiceAvatar 动态 import，所以 @dicebear/core 的体积不会进首屏 chunk。
 */
import {Avatar as DiceAvatarCore, Style} from "@dicebear/core";
import initialsStyle from "@dicebear/styles/initials.json" with {type: "json"};
import voxelBotStyle from "@dicebear/styles/voxel-bot.json" with {type: "json"};

/**
 * 风格定义表。样式 JSON 是静态资源，浏览器端 import 会被 Vite 内联，
 * 不会在运行时去网络取。
 *
 * 许可：voxel-bot 与 initials 都是 CC0 1.0，可商用、无需署名。
 * 换风格时务必查 https://www.dicebear.com/licenses/ —— 各风格许可不同，
 * CC BY 4.0 的需要署名，artist's own terms 的（如 bottts / avataaars）
 * 商用前得读作者条款。
 */
const STYLE_DEFINITIONS = {
  /** Agent 用：机器人形象，小尺寸（29px）下辨识度最好。 */
  agent: voxelBotStyle,
  /** 用户用：首字母块，轻量且语义上就是"人"。 */
  user: initialsStyle,
} as const;

export type DiceAvatarKind = keyof typeof STYLE_DEFINITIONS;

// Style 实例可以跨 avatar 复用：解析一次，之后每次渲染只跑渲染器。
const PARSED_STYLES = new Map<DiceAvatarKind, Style<unknown>>();

function parsedStyle(kind: DiceAvatarKind): Style<unknown> {
  const cached = PARSED_STYLES.get(kind);
  if (cached) return cached;
  const style = new Style<unknown>(STYLE_DEFINITIONS[kind] as never);
  PARSED_STYLES.set(kind, style);
  return style;
}

/**
 * 生成头像的 data URI。
 */
export function diceAvatarDataUri(
  seed: string,
  kind: DiceAvatarKind = "agent",
  size = 64,
): string {
  const avatar = new DiceAvatarCore(parsedStyle(kind), {seed, size});
  return avatar.toDataUri();
}
