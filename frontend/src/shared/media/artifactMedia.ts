import {api} from "../../api";

/** 界面能内联渲染的图片扩展名；必须与后端 `INLINE_IMAGE_TYPES` 保持一致。 */
const IMAGE_EXTENSIONS = new Set(["png", "jpg", "jpeg", "webp", "gif", "bmp"]);

export function artifactFilename(path: string): string {
  return path.replace(/\\/g, "/").split("/").pop() || path;
}

export function isImageArtifact(path: string): boolean {
  const name = artifactFilename(path);
  const dot = name.lastIndexOf(".");
  return dot >= 0 && IMAGE_EXTENSIONS.has(name.slice(dot + 1).toLowerCase());
}

// 产物一经落盘就不再变化，所以 object URL 可以按 id 复用整个页面生命周期：
// 抽屉反复开关、缩略图和大图共用同一份字节，不会重复下载。
const urls = new Map<string, string>();
const pending = new Map<string, Promise<string>>();

export function artifactImageUrl(id: string): Promise<string> {
  const cached = urls.get(id);
  if (cached) return Promise.resolve(cached);
  const inFlight = pending.get(id);
  if (inFlight) return inFlight;
  const task = api
    .artifactContent(id)
    .then((blob) => {
      const url = URL.createObjectURL(blob);
      urls.set(id, url);
      return url;
    })
    .finally(() => {
      pending.delete(id);
    });
  pending.set(id, task);
  return task;
}
