import {useAuth} from "../../stores/auth";
import "../ui/watermark.css";

/**
 * 可见水印 / 文档指纹的展示层。
 *
 * 水印文本由当前用户、时间、资源与级别组成；真正的可核验指纹在下载响应头
 * `X-Content-Watermark` 里（服务端 HMAC），这里只负责“看得见”。
 *
 * 位置说明：本文件依赖 `stores/auth`，属于**应用组件**，不放进 `shared/ui` 设计系统。
 */
export function VisibleWatermark({scope, level}: {scope: string; level?: string | null}) {
  const me = useAuth((state) => state.me);
  const stamp = new Date().toLocaleString();
  const text = [me?.name || "unknown", stamp, level || "", scope].filter(Boolean).join(" · ");
  const slots = Array.from({length: 12}, (_, index) => `watermark-${index}`);
  return (
    <div className="visible-watermark" aria-hidden="true">
      {slots.map((slot) => (
        <span key={slot}>{text}</span>
      ))}
    </div>
  );
}
