import {memo, type ReactNode, useLayoutEffect, useRef, useState} from "react";

const observers = new WeakMap<
  Element,
  {observer: IntersectionObserver; listeners: Map<Element, (visible: boolean) => void>}
>();
export const VirtualRow = memo(function VirtualRow({
  children,
  anchor,
  initial,
}: {
  children: ReactNode;
  anchor: string;
  initial: boolean;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const height = useRef(154);
  const [visible, show] = useState(initial || typeof IntersectionObserver === "undefined");
  useLayoutEffect(() => {
    const el = ref.current;
    const root = el?.parentElement;
    if (!el || !root || typeof IntersectionObserver === "undefined") return;
    let group = observers.get(root);
    if (!group) {
      const listeners = new Map<Element, (visible: boolean) => void>();
      const observer = new IntersectionObserver(
        (entries) => {
          for (const entry of entries) listeners.get(entry.target)?.(entry.isIntersecting);
        },
        {root, rootMargin: "1000px 0px"},
      );
      group = {observer, listeners};
      observers.set(root, group);
    }
    group.listeners.set(el, (active) => {
      if (!active && (el.contains(document.activeElement) || el.classList.contains("chat-find-target")))
        return;
      if (!active && el.offsetHeight) height.current = el.offsetHeight;
      show(active);
    });
    group.observer.observe(el);
    return () => {
      group.observer.unobserve(el);
      group.listeners.delete(el);
      if (!group.listeners.size) {
        group.observer.disconnect();
        observers.delete(root);
      }
    };
  }, []);
  return (
    <div
      ref={ref}
      id={anchor}
      style={{flex: "0 0 auto", minWidth: 0, height: visible ? "auto" : height.current}}
    >
      {visible ? children : null}
    </div>
  );
});
export function nearestRow(items: readonly {id: string}[], prefix: string, top: number) {
  let lo = 0,
    hi = items.length;
  while (lo < hi) {
    const mid = Math.floor((lo + hi) / 2);
    const node = document.getElementById(prefix + "-" + items[mid].id);
    if (node && node.getBoundingClientRect().top <= top) lo = mid + 1;
    else hi = mid;
  }
  return items[Math.max(0, lo - 1)]?.id;
}
