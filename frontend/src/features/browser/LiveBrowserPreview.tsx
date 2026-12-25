import {ClipboardPaste, Copy, MousePointer2} from "lucide-react";
import {type MouseEvent, type KeyboardEvent, useEffect, useEffectEvent, useRef, useState} from "react";
import {Button, Inline, Input, UnstyledButton} from "@prism/ui";
import {VisibleWatermark} from "@shared/app/VisibleWatermark";
import {getApiBase} from "../../client/config";
import {authedInit, request, tokenStore} from "../../client/transport";
import {usePreferences} from "../../preferences/Preferences";

export function LiveBrowserPreview({profile}: {profile: string}) {
  const {t} = usePreferences();
  const [frame, setFrame] = useState<{url: string; revision: string | null}>();
  const [failed, setFailed] = useState(false);
  const [interactive, setInteractive] = useState(false);
  const surface = useRef<HTMLButtonElement>(null);
  const queue = useRef(Promise.resolve());
  const generation = useRef(0);
  const [draft, setDraft] = useState("");
  const [feedback, setFeedback] = useState("");
  const [clickError, setClickError] = useState("");
  const sessionPath = `/browser/sessions/${encodeURIComponent(profile)}`;

  useEffect(() => {
    const controller = new AbortController();
    let timer: number | undefined;
    async function refresh() {
      try {
        const response = await fetch(
          `${getApiBase()}${sessionPath}/frame`,
          authedInit({signal: controller.signal}, tokenStore.get()),
        );
        if (!response.ok) throw new Error(String(response.status));
        if (response.status !== 204) {
          const image = await response.blob();
          if (!controller.signal.aborted) {
            setFrame({url: URL.createObjectURL(image), revision: response.headers.get("X-Browser-Frame")});
          }
        }
        if (!controller.signal.aborted)
          timer = window.setTimeout(() => void refresh(), interactive ? 350 : 1000);
      } catch {
        if (!controller.signal.aborted) setFailed(true);
      }
    }
    void refresh();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [sessionPath, interactive]);

  useEffect(() => {
    if (frame) return () => URL.revokeObjectURL(frame.url);
  }, [frame]);

  useEffect(() => {
    if (interactive) surface.current?.focus({preventScroll: true});
    return () => {
      generation.current++;
    };
  }, [interactive]);

  function enqueue(task: () => Promise<void>) {
    const epoch = generation.current;
    queue.current = queue.current.then(async () => {
      if (epoch !== generation.current) return;
      setClickError("");
      setFeedback("");
      try {
        await task();
      } catch (error) {
        if (epoch !== generation.current) return;
        generation.current++;
        setClickError(error instanceof Error ? error.message : t("操作失败"));
      }
    });
  }

  function input(data: Record<string, unknown>) {
    const revision = frame?.revision;
    if (!revision || !interactive) return;
    enqueue(async () => {
      const result = await request<{text: string}>(`${sessionPath}/input`, {
        method: "POST",
        body: JSON.stringify({revision, ...data}),
      });
      if (data.kind === "copy") {
        if (!result.text) {
          setFeedback(t("请先在远程页面选中文字"));
          return;
        }
        try {
          await navigator.clipboard.writeText(result.text);
          setFeedback(t("已复制选中文字"));
        } catch {
          setClickError(t("无法访问剪贴板，请检查权限"));
        }
      }
    });
  }

  function sendDraft() {
    if (!draft || !frame?.revision) return;
    input({kind: "text", text: draft});
    setDraft("");
    surface.current?.focus({preventScroll: true});
  }

  async function paste() {
    const epoch = generation.current;
    try {
      const text = await navigator.clipboard.readText();
      if (text && generation.current === epoch) input({kind: "text", text});
    } catch {
      setClickError(t("无法访问剪贴板，请检查权限"));
    }
  }

  function click(event: MouseEvent<HTMLButtonElement>) {
    const revision = frame?.revision;
    if (!revision || event.detail > 1) return;
    event.currentTarget.focus({preventScroll: true});
    const bounds = event.currentTarget.getBoundingClientRect();
    const x = event.detail ? (event.clientX - bounds.left) / bounds.width : 0.5;
    const y = event.detail ? (event.clientY - bounds.top) / bounds.height : 0.5;
    if (x < 0 || x >= 1 || y < 0 || y >= 1) return;
    enqueue(async () => {
      await request(`${sessionPath}/click`, {
        method: "POST",
        body: JSON.stringify({revision, x, y}),
      });
    });
  }

  function keyDown(event: KeyboardEvent<HTMLButtonElement>) {
    if (event.nativeEvent.isComposing || event.altKey) return;
    const key = event.key;
    if (event.ctrlKey || event.metaKey) {
      const shortcut = key.toLowerCase();
      if (!["a", "c", "v"].includes(shortcut)) return;
      event.preventDefault();
      if (shortcut === "c") input({kind: "copy"});
      if (shortcut === "v") void paste();
      if (shortcut === "a") input({kind: "key", key: "SelectAll"});
      return;
    }
    if (key.length === 1) {
      event.preventDefault();
      input({kind: "text", text: key});
    } else if (
      [
        "Enter",
        "Backspace",
        "Delete",
        "ArrowLeft",
        "ArrowRight",
        "ArrowUp",
        "ArrowDown",
        "Home",
        "End",
        "PageUp",
        "PageDown",
      ].includes(key)
    ) {
      event.preventDefault();
      input({kind: "key", key, shift: event.shiftKey});
    }
  }

  const scroll = useEffectEvent((x: number, y: number, dx: number, dy: number) => {
    input({kind: "wheel", x, y, dx, dy});
  });
  useEffect(() => {
    const node = surface.current;
    if (!interactive || !node) return;
    let timer: number | undefined;
    let dx = 0,
      dy = 0;
    function wheel(event: WheelEvent) {
      if (!node || event.ctrlKey) return;
      const rect = node.getBoundingClientRect();
      const x = (event.clientX - rect.left) / rect.width,
        y = (event.clientY - rect.top) / rect.height;
      if (x < 0 || x >= 1 || y < 0 || y >= 1) return;
      event.preventDefault();
      const scale = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? rect.height : 1;
      dx = Math.max(-4096, Math.min(4096, dx + event.deltaX * scale));
      dy = Math.max(-4096, Math.min(4096, dy + event.deltaY * scale));
      timer ??= window.setTimeout(() => {
        scroll(x, y, dx, dy);
        dx = dy = 0;
        timer = undefined;
      }, 65);
    }
    node.addEventListener("wheel", wheel, {passive: false});
    return () => {
      node.removeEventListener("wheel", wheel);
      window.clearTimeout(timer);
    };
  }, [interactive]);

  if (failed) return <p role="status">{t("图片加载失败")}</p>;
  if (!frame) return <p role="status">{t("正在加载图片")}</p>;
  return (
    <div style={{display: "grid", gap: 10, minWidth: 0}}>
      <Inline wrap>
        <Button
          type={interactive ? "primary" : "default"}
          icon={<MousePointer2 size={15} />}
          disabled={!interactive && !frame.revision}
          aria-pressed={interactive}
          onClick={() => {
            setInteractive(!interactive);
            setClickError("");
            setDraft("");
            setFeedback("");
          }}
        >
          {interactive ? t("退出交互") : t("启用交互")}
        </Button>
        {interactive && (
          <>
            <Button icon={<Copy size={15} />} onClick={() => input({kind: "copy"})}>
              {t("复制选中文字")}
            </Button>
            <Button icon={<ClipboardPaste size={15} />} onClick={() => void paste()}>
              {t("粘贴文本")}
            </Button>
            <Button onClick={() => input({kind: "key", key: "Tab"})}>Tab</Button>
            <Button onClick={() => input({kind: "key", key: "Escape"})}>Esc</Button>
          </>
        )}
      </Inline>
      {!frame.revision && <span role="status">{t("缺少画面版本号，请检查后端跨域配置")}</span>}
      {interactive && (
        <>
          <div style={{display: "grid", gridTemplateColumns: "minmax(0,1fr) auto", gap: 8}}>
            <Input
              aria-label={t("发送到网页的文字")}
              placeholder={t("点击网页输入框后，在此输入中文或粘贴文字")}
              value={draft}
              maxLength={16384}
              onChange={(e) => setDraft(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.nativeEvent.isComposing) {
                  e.preventDefault();
                  sendDraft();
                }
              }}
            />
            <Button disabled={!draft} onClick={sendDraft}>
              {t("发送文字")}
            </Button>
          </div>
          <span style={{fontSize: 12, color: "var(--muted)"}}>
            {t("点击画面后可直接打字、滚动，使用 Ctrl+A 全选、Ctrl+C 复制、Ctrl+V 粘贴。")}
          </span>
        </>
      )}
      {(clickError || feedback) && <span role="status">{clickError || feedback}</span>}
      <div className="watermark-host">
        {interactive ? (
          <UnstyledButton
            ref={surface}
            type="button"
            onClick={click}
            onKeyDown={keyDown}
            aria-label={t("点击浏览器画面")}
            style={{
              display: "block",
              maxWidth: "100%",
              padding: 0,
              border: 0,
              margin: "0 auto",
              cursor: "crosshair",
            }}
          >
            <img draggable={false} className="artifact-image-large" src={frame.url} alt={t("实时预览")} />
          </UnstyledButton>
        ) : (
          <img className="artifact-image-large" src={frame.url} alt={t("实时预览")} />
        )}
        <VisibleWatermark scope={profile} />
      </div>
    </div>
  );
}
