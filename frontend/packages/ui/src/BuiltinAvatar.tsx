/**
 * 内置头像：机器人（DiceBear voxel-bot，CC0）、小动物与卡通人物（emoji）。
 *
 * Agent Studio 与个人资料页共用同一套图标：
 *   - 头像选择器直接渲染这些预设；
 *   - 用户没有自定义头像时，按显示名确定性地挑一张内置头像。
 *
 * 全部本地生成，不请求第三方图片服务；选择预设时再光栅化成 PNG 交给上传接口，
 * 这样「内置头像」与「上传头像」走同一条存储与校验路径。
 */
import {DiceAvatar} from "./DiceAvatar";

export const BUILTIN_AVATAR_CATEGORIES = ["机器人", "小动物", "卡通人物"] as const;
export type BuiltinAvatarCategory = (typeof BUILTIN_AVATAR_CATEGORIES)[number];

const ROBOT_AVATARS = Array.from({length: 36}, (_, index) => `agent-avatar-preset-${index + 1}`);
const ANIMAL_AVATARS = [
  "🐱",
  "🐶",
  "🐰",
  "🦊",
  "🐼",
  "🐨",
  "🐻",
  "🐯",
  "🦁",
  "🐸",
  "🐵",
  "🐹",
  "🐧",
  "🦉",
  "🐥",
  "🦄",
  "🐭",
  "🐮",
  "🐷",
  "🐴",
  "🐺",
  "🐲",
  "🦝",
  "🐿️",
  "🦔",
  "🦥",
  "🐘",
  "🦒",
  "🐢",
  "🐙",
  "🐳",
  "🐬",
  "🦀",
  "🦋",
  "🐝",
  "🐞",
];
const CHARACTER_AVATARS = [
  "🧑‍🚀",
  "🧑‍🔬",
  "🧑‍🎨",
  "🧑‍🍳",
  "🧑‍💻",
  "🧑‍🚒",
  "🧑‍✈️",
  "🧑‍🌾",
  "👩‍🎤",
  "👨‍🏫",
  "🧙",
  "🧚",
  "🧝",
  "🦸",
  "🥷",
  "🎅",
  "🧑‍⚕️",
  "🧑‍🎓",
  "🧑‍⚖️",
  "🧑‍🔧",
  "🧑‍🏭",
  "🧑‍💼",
  "👷",
  "🕵️",
  "👮",
  "💂",
  "🤴",
  "🤵",
  "🧛",
  "🧜",
  "🧞",
  "🦹",
  "🤠",
  "🥸",
  "🤡",
  "👽",
];

export const BUILTIN_AVATARS: Record<BuiltinAvatarCategory, readonly string[]> = {
  机器人: ROBOT_AVATARS,
  小动物: ANIMAL_AVATARS,
  卡通人物: CHARACTER_AVATARS,
};

const ROBOT_AVATAR_SET = new Set(ROBOT_AVATARS);

export function isRobotAvatar(preset: string): boolean {
  return ROBOT_AVATAR_SET.has(preset);
}

/** FNV-1a：只为「同一个显示名总是同一张脸」，不需要密码学强度。 */
function hashSeed(seed: string): number {
  let hash = 2166136261;
  for (let index = 0; index < seed.length; index += 1) {
    hash ^= seed.charCodeAt(index);
    hash = Math.imul(hash, 16777619);
  }
  return hash >>> 0;
}

/**
 * 没有自定义头像时的默认头像。
 *
 * 只从机器人预设里挑：DiceBear 的 voxel-bot 是 CC0，离线可用；
 * 小动物/卡通人物是 emoji，留给用户自己选，不做默认值。
 */
export function defaultBuiltinAvatar(seed: string): string {
  const robots = BUILTIN_AVATARS.机器人;
  return robots[hashSeed(seed || "user") % robots.length];
}

export type BuiltinAvatarProps = {
  preset: string;
  size?: number;
  shape?: "circle" | "square";
  className?: string;
  title?: string;
};

/** 渲染一张内置头像：机器人走 DiceBear，emoji 走文本。 */
export function BuiltinAvatar({preset, size = 32, shape = "square", className, title}: BuiltinAvatarProps) {
  if (isRobotAvatar(preset)) {
    return (
      <DiceAvatar seed={preset} kind="agent" size={size} shape={shape} className={className} title={title} />
    );
  }
  const classNames = `ui-avatar ui-avatar-${shape} ui-avatar-emoji${className ? ` ${className}` : ""}`;
  return (
    <span
      className={classNames}
      style={{width: size, height: size, fontSize: Math.round(size * 0.6)}}
      {...(title ? {role: "img", "aria-label": title} : {"aria-hidden": true})}
    >
      {preset}
    </span>
  );
}

/** 把内置预设画成 PNG，供现有的头像上传接口使用。 */
export async function builtinAvatarFile(preset: string, size = 128): Promise<File> {
  const canvas = document.createElement("canvas");
  canvas.width = size;
  canvas.height = size;
  const context = canvas.getContext("2d");
  if (!context) throw new Error("Could not render avatar");
  if (isRobotAvatar(preset)) {
    const {diceAvatarDataUri} = await import("./diceAvatarCore");
    const image = new Image();
    image.src = diceAvatarDataUri(preset, "agent", size);
    await image.decode();
    context.drawImage(image, 0, 0, size, size);
  } else {
    context.fillStyle = "#e4f3ed";
    context.fillRect(0, 0, size, size);
    context.font = '84px "Segoe UI Emoji", "Apple Color Emoji", "Noto Color Emoji", sans-serif';
    context.textAlign = "center";
    context.textBaseline = "middle";
    context.fillStyle = "#162321";
    context.fillText(preset, size / 2, size / 2, 108);
  }
  const blob = await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, "image/png"));
  if (!blob) throw new Error("Could not encode avatar");
  return new File([blob], "avatar.png", {type: "image/png"});
}
