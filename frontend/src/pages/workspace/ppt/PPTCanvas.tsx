import {Button, Textarea, UnstyledButton} from "@prism/ui";
import {useEffect, useRef, useState, type CSSProperties} from "react";
import {createPortal} from "react-dom";
import {usePreferences} from "../../../preferences/Preferences";
import {cardLines, layoutOf, type PPTSlide, themes} from "./PPTDocument";

type CanvasProps = {
  slide: PPTSlide;
  index: number;
  update?: (patch: Partial<PPTSlide>) => void;
  finish?: () => void;
};
export function PPTCanvas({slide, index, update, finish}: CanvasProps) {
  const {t} = usePreferences();
  const [field, setField] = useState<"title" | "body">();
  const layout = layoutOf(slide, index);
  const align = slide.align ?? (layout === "end" ? "center" : "left");
  const title = slide.title || (update ? t("幻灯片标题") : "");
  const body = slide.body || (update ? t("正文要点") : "");
  function render(part: "title" | "body") {
    const label = part === "title" ? t("幻灯片标题") : t("正文要点");
    const text = part === "title" ? title : body;
    if (field === part && update)
      return (
        <Textarea
          aria-label={label}
          ref={(node) => {
            if (node && node !== document.activeElement) node.focus();
          }}
          rows={part === "title" ? 2 : 4}
          value={slide[part]}
          onChange={(e) => update({[part]: e.target.value})}
          onBlur={() => {
            finish?.();
            setField(undefined);
          }}
          onKeyDown={(e) => {
            if (e.key === "Escape") e.currentTarget.blur();
          }}
        />
      );
    const content =
      part === "body" && layout === "cards" && slide.body ? (
        <span className="ppt-cards">
          {cardLines(body).map((line, i) => (
            // biome-ignore lint/suspicious/noArrayIndexKey: Fixed card slots.
            <span key={i}>{line}</span>
          ))}
        </span>
      ) : (
        text
      );
    if (!update) return content;
    return (
      <UnstyledButton
        className="ppt-inline"
        aria-label={t("编辑画布中的{0}", label)}
        title={t("双击编辑")}
        onDoubleClick={() => setField(part)}
        onKeyDown={(e) => {
          if (e.key === "Enter" || e.key === "F2") setField(part);
        }}
      >
        {content}
      </UnstyledButton>
    );
  }
  return (
    <div
      className="ppt-canvas"
      data-layout={layout}
      data-cover={layout === "cover" || layout === "end"}
      style={{textAlign: align}}
    >
      <strong style={{fontSize: `${(slide.fontSize ?? (title.length > 55 ? 22 : 34)) / 8.25}cqi`}}>
        {render("title")}
      </strong>
      <div className="ppt-copy">{render("body")}</div>
    </div>
  );
}

export function PPTShow({
  slides,
  start,
  theme,
  close,
}: {
  slides: PPTSlide[];
  start: number;
  theme: number;
  close: (index: number) => void;
}) {
  const {t} = usePreferences();
  const [page, setPage] = useState(start);
  const panel = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const node = panel.current;
    if (!node) return;
    const previous = document.activeElement;
    node.focus();
    void node.requestFullscreen?.().catch(() => {});
    const change = () => {
      if (!document.fullscreenElement) node.querySelector<HTMLButtonElement>(".ppt-exit")?.click();
    };
    document.addEventListener("fullscreenchange", change);
    return () => {
      document.removeEventListener("fullscreenchange", change);
      if (document.fullscreenElement === node) void document.exitFullscreen().catch(() => {});
      if (previous instanceof HTMLElement) previous.focus();
    };
  }, []);
  function go(value: number) {
    setPage(Math.max(0, Math.min(slides.length - 1, value)));
  }
  return createPortal(
    <div
      className="ppt-show"
      ref={panel}
      role="dialog"
      aria-modal="true"
      aria-label={t("幻灯片放映")}
      tabIndex={-1}
      style={{"--deck": themes[theme].base, "--stripe": themes[theme].accent} as CSSProperties}
      onKeyDown={(e) => {
        if (e.key === "Escape") close(page);
        else if (e.key === "Home") go(0);
        else if (e.key === "End") go(slides.length - 1);
        else if (["ArrowRight", "ArrowDown", "PageDown", " "].includes(e.key)) go(page + 1);
        else if (["ArrowLeft", "ArrowUp", "PageUp"].includes(e.key)) go(page - 1);
        else return;
        e.preventDefault();
      }}
    >
      <PPTCanvas slide={slides[page]} index={page} key={page} />
      <div className="ws-actions">
        <Button disabled={!page} onClick={() => go(page - 1)}>
          {t("上一页")}
        </Button>
        {t("第 {0} 页，共 {1} 页", page + 1, slides.length)}
        <Button disabled={page === slides.length - 1} onClick={() => go(page + 1)}>
          {t("下一页")}
        </Button>
        <Button className="ppt-exit" onClick={() => close(page)}>
          {t("退出放映")}
        </Button>
      </div>
    </div>,
    document.body,
  );
}
